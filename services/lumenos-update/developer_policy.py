"""Pure developer-channel policy and metadata checks.

These functions do not verify signatures, read trusted settings, authorize a
write, or update replay floors. The root adapter must retain verified raw bytes,
load its own protected policy, and recheck that policy before mutation.
"""
import base64
import binascii
import datetime
import hashlib
import ipaddress
import json
import re
import ssl
from dataclasses import dataclass
from urllib.parse import urlsplit

MAX_POLICY = 16 * 1024
MAX_CHANNEL = 64 * 1024
MAX_REVISION = (1 << 53) - 1
COMPONENTS = ('ui', 'os')
STABLE_PRINCIPAL = 'lumenos-release'
DEV_PRINCIPAL = 'lumenos-development'
STABLE_NAMESPACES = {'ui': 'lumenos-update', 'os': 'lumenos-os-update'}
DEV_NAMESPACES = {'ui': 'lumenos-update-dev', 'os': 'lumenos-os-update-dev'}
OFFICIAL_FINGERPRINT = 'SHA256:G7ULs/6eWoLg9N+76R3BkSqIh40qRXRRJPWPNl24fbs'
HEX = re.compile(r'[0-9a-f]{64}\Z')
FP = re.compile(r'SHA256:[A-Za-z0-9+/]{43}\Z')
CORE = r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'
SEMVER = re.compile(CORE + r'(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z')
DEV = re.compile(CORE + r'-dev\.([0-9]{8})\.([1-9][0-9]*)\Z')


class PolicyError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise PolicyError(message)


def exact(value, fields, what):
    require(type(value) is dict and set(value) == set(fields), what + ' fields are invalid')


def integer(value, minimum, what):
    require(type(value) is int and minimum <= value <= MAX_REVISION, what + ' is invalid')
    return value


def strict_json(raw, limit, what):
    require(type(raw) is bytes and 0 < len(raw) <= limit, what + ' size is invalid')

    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, what + ' has duplicate fields')
            result[key] = value
        return result

    def invalid_constant(_):
        raise PolicyError(what + ' has a non-finite number')

    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=unique,
                          parse_constant=invalid_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        if isinstance(exc, PolicyError):
            raise
        raise PolicyError(what + ' is invalid JSON') from exc


def version(value):
    require(type(value) is str and 0 < len(value) <= 64, 'version is invalid')
    match = SEMVER.fullmatch(value)
    require(match is not None, 'version is not canonical semver')
    major, minor, patch, pre = match.groups()
    require(all(int(n) <= (1 << 31) - 1 for n in (major, minor, patch)),
            'version core exceeds bounds')
    identifiers = pre.split('.') if pre is not None else []
    require(all(not p.isdigit() or p == '0' or not p.startswith('0')
                for p in identifiers), 'version has a noncanonical numeric identifier')
    development = any(p.lower().startswith('dev') for p in identifiers)
    if development:
        dev = DEV.fullmatch(value)
        require(dev is not None, 'developer version must be X.Y.Z-dev.YYYYMMDD.N')
        date, sequence = dev.groups()[-2:]
        try:
            datetime.date(int(date[:4]), int(date[4:6]), int(date[6:8]))
        except ValueError as exc:
            raise PolicyError('developer version date is invalid') from exc
        integer(int(sequence), 1, 'developer version sequence')
    order = (int(major), int(minor), int(patch), pre is None,
             tuple((0, int(p)) if p.isdigit() else (1, p) for p in identifiers))
    return development, order


def https_url(value):
    require(type(value) is str and 0 < len(value) <= 2048 and value.isascii(),
            'channel URL is invalid')
    require(not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)
            and '%' not in value and '\\' not in value, 'channel URL is not canonical')
    try:
        parsed = urlsplit(value)
        host, port = parsed.hostname, parsed.port
    except ValueError as exc:
        raise PolicyError('channel URL authority is invalid') from exc
    require(value.startswith('https://') and parsed.scheme == 'https' and host and not parsed.username
            and not parsed.password and '@' not in parsed.netloc
            and not parsed.query and not parsed.fragment, 'only plain HTTPS channel URLs are allowed')
    try:
        address = ipaddress.ip_address(host)
        normalized = '[' + address.compressed + ']' if address.version == 6 else str(address)
    except ValueError:
        require(len(host) <= 253 and re.fullmatch(
            r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*', host),
            'channel URL host is invalid')
        normalized = host
    require(port is None or 1 <= port <= 65535, 'channel URL port is invalid')
    authority = normalized + (':' + str(port) if port is not None else '')
    require(parsed.netloc == authority, 'channel URL authority is not canonical')
    pieces = parsed.path.split('/')
    require(parsed.path.startswith('/') and len(pieces) > 1 and pieces[-1]
            and all(p not in ('', '.', '..') and re.fullmatch(r'[A-Za-z0-9._~-]+', p)
                    for p in pieces[1:]), 'channel URL path is not canonical')
    if port == 443:
        return 'https://' + normalized + parsed.path
    return value


@dataclass(frozen=True)
class PublicKey:
    text: str
    fingerprint: str

    def allowed_signers(self, component):
        require(component in COMPONENTS, 'component is invalid')
        return (DEV_PRINCIPAL + ' namespaces="' + DEV_NAMESPACES[component]
                + '" ' + self.text + '\n').encode('ascii')


def decode_public_key(value):
    require(type(value) is str and len(value) <= 128, 'developer public key is invalid')
    fields = value.split(' ')
    require(len(fields) == 2 and fields[0] == 'ssh-ed25519',
            'developer key must be a plain ed25519 public key without comments or options')
    try:
        raw = base64.b64decode(fields[1], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise PolicyError('developer public key encoding is invalid') from exc
    require(len(raw) == 51 and raw[:19] == b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20'
            and any(raw[19:]) and base64.b64encode(raw).decode('ascii') == fields[1],
            'developer public key wire encoding is invalid')
    fingerprint = 'SHA256:' + base64.b64encode(hashlib.sha256(raw).digest()).decode('ascii').rstrip('=')
    return PublicKey(value, fingerprint)


def public_key(value, reserved=()):
    require(type(reserved) in (tuple, list, frozenset, set), 'reserved signer set is invalid')
    reserved = tuple(reserved)
    parsed = decode_public_key(value)
    require(all(type(fp) is str and FP.fullmatch(fp) for fp in reserved),
            'reserved signer set is invalid')
    require(parsed.fingerprint not in (OFFICIAL_FINGERPRINT, *reserved),
            'a stable signing key cannot also be a developer key')
    return parsed


@dataclass(frozen=True)
class CertificateAuthority:
    pem: str
    sha256: str


def certificate_authority(value, *, validate_certificate=True):
    exact(value, ('pem', 'sha256'), 'developer CA')
    pem, pin = value['pem'], value['sha256']
    require(type(pem) is str and pem.isascii() and len(pem) <= 8192
            and type(pin) is str and HEX.fullmatch(pin), 'developer CA is invalid')
    pem = pem.replace('\r\n', '\n')
    require(re.fullmatch(r'-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\n]+\n-----END CERTIFICATE-----\n?', pem),
            'developer CA must contain one PEM certificate')
    try:
        der = ssl.PEM_cert_to_DER_cert(pem)
        if validate_certificate:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_verify_locations(cadata=pem)
            certificates = context.get_ca_certs(binary_form=True)
    except (ValueError, ssl.SSLError) as exc:
        raise PolicyError('developer CA certificate is invalid') from exc
    if validate_certificate: require(certificates == [der], 'developer certificate must be a CA')
    require(hashlib.sha256(der).hexdigest() == pin, 'developer CA fingerprint differs')
    return CertificateAuthority(ssl.DER_cert_to_PEM_cert(der), pin)


@dataclass(frozen=True)
class Endpoint:
    url: str
    key: PublicKey
    ca: CertificateAuthority


@dataclass(frozen=True)
class Selection:
    component: str
    url: str
    policy_revision: int
    endpoint: object

    @property
    def manual_only(self):
        return self.endpoint is not None

    def role_for_version(self, text):
        development, _ = version(text)
        require(not development or self.endpoint is not None,
                'developer versions require an enabled component developer channel')
        return 'developer' if development else 'stable'


@dataclass(frozen=True)
class Policy:
    enabled: bool
    revision: int
    endpoints: tuple

    def select(self, component, stable_url):
        require(component in COMPONENTS, 'component is invalid')
        endpoint = self.endpoints[COMPONENTS.index(component)] if self.enabled else None
        # Stable sources retain the legacy HTTPS contract. Canonical transport
        # spelling is required only for owner-configured private developer sources.
        if endpoint is None:
            require(type(stable_url) is str and 0<len(stable_url)<=2048 and stable_url.startswith('https://')
                    and not any(ord(c)<32 or ord(c)==127 for c in stable_url), 'stable channel URL must use HTTPS')
        return Selection(component, endpoint.url if endpoint else stable_url, self.revision, endpoint)


def off():
    return Policy(False, 0, (None, None))


def parse_policy(raw, reserved_fingerprints=(), *, validate_dormant=True):
    value = strict_json(raw, MAX_POLICY, 'developer policy')
    exact(value, ('schema', 'enabled', 'revision', 'components'), 'developer policy')
    require(type(value['schema']) is int and value['schema'] == 1
            and type(value['enabled']) is bool, 'developer policy schema or enabled state is invalid')
    revision = integer(value['revision'], 1, 'developer policy revision')
    exact(value['components'], COMPONENTS, 'developer components')
    endpoints = []
    for component in COMPONENTS:
        row = value['components'][component]
        if row is None:
            endpoints.append(None)
            continue
        exact(row, ('url', 'key', 'ca'), 'developer endpoint')
        # Off is explicit authorization to use stable only. Dormant data still
        # has strict shape, bounds, wire encoding and certificate digest checks;
        # TLS compatibility/current signer-role checks cannot disable stable.
        validate = value['enabled'] or validate_dormant
        key = public_key(row['key'], reserved_fingerprints) if validate else decode_public_key(row['key'])
        endpoints.append(Endpoint(https_url(row['url']), key,
                                  certificate_authority(row['ca'], validate_certificate=validate)))
    return Policy(value['enabled'], revision, tuple(endpoints))


@dataclass(frozen=True)
class Floor:
    source_id: str
    revision: int
    sha256: str


@dataclass(frozen=True)
class MetadataIdentity:
    component: str
    version: str
    role: str
    namespace: str
    signer: str
    raw_sha256: str
    revision: int
    source_id: str
    policy_revision: int


def admit_verified_metadata(raw, selection, verified_role, signer, floor=None):
    """Check role/version/replay after the caller verifies the EXACT raw signature.

    The caller supplies the actual verified signer fingerprint, not metadata's
    claim. The resulting identity is comparison data, not update authority.
    """
    require(isinstance(selection, Selection), 'selection is invalid')
    require(type(signer) is str and FP.fullmatch(signer), 'verified signer is invalid')
    value = strict_json(raw, MAX_CHANNEL, 'channel')
    require(type(value) is dict and type(value.get('schema')) is int and value['schema'] == 1
            and value.get('component') == selection.component, 'channel component or schema differs')
    role = selection.role_for_version(value.get('version'))
    require(verified_role == role, 'verified signer role differs from the version role')
    revision = 0
    if role == 'developer':
        require(value.get('channel') == 'dev', 'developer channel name must be dev')
        exact(value.get('development'), ('schema', 'revision'), 'developer metadata')
        marker = value['development']
        require(type(marker['schema']) is int and marker['schema'] == 1,
                'developer metadata schema differs')
        revision = integer(marker['revision'], 1, 'developer metadata revision')
        require(signer == selection.endpoint.key.fingerprint, 'developer signer differs from component policy')
    else:
        require('development' not in value and value.get('channel') in ('stable', 'beta'),
                'stable-role metadata cannot claim a developer channel')
    digest = hashlib.sha256(raw).hexdigest()
    namespace = (DEV_NAMESPACES if role == 'developer' else STABLE_NAMESPACES)[selection.component]
    # Publisher authority is signed; transport location is not. Moving the same
    # publisher to another URL must never reset its accepted revision floor.
    source = {'component': selection.component, 'namespace': namespace, 'signer': signer}
    source_id = hashlib.sha256(json.dumps(source, sort_keys=True, separators=(',', ':')).encode('ascii')).hexdigest()
    if floor is not None:
        require(role == 'developer' and isinstance(floor, Floor), 'revision floor role is invalid')
        require(floor.source_id == source_id, 'revision floor belongs to another source')
        integer(floor.revision, 1, 'saved metadata revision')
        require(type(floor.sha256) is str and HEX.fullmatch(floor.sha256), 'saved metadata digest is invalid')
        require(revision >= floor.revision, 'developer metadata revision went backwards')
        require(revision != floor.revision or digest == floor.sha256,
                'equal developer revision has different bytes')
    return MetadataIdentity(selection.component, value['version'], role, namespace, signer,
                            digest, revision, source_id, selection.policy_revision)
