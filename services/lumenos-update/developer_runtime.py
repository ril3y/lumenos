"""Developer updater context: protected policy, verified role and replay history.

The updater owns the global mutation lock, validates its full component payload
schema, then calls accept(). Context comparison data is never an IPC capability.
Library modules and stable signers must be loaded from trusted image files by
the root adapter; tests supply explicit synthetic-root dependencies.
"""
from contextlib import contextmanager
from dataclasses import asdict
import inspect
import json
import shlex
import urllib.error
from urllib.parse import urlsplit

FLOOR_PARTS = ('var', 'lib', 'lumenos-update')
FLOOR_NAME = 'developer-floors.json'
MAX_FLOORS = 128
MAX_FLOOR_BYTES = 128 * 1024


class DeveloperError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise DeveloperError(message)


class Floors:
    def __init__(self, policy, store):
        self.policy, self.store = policy, store

    def _parse(self, raw):
        if raw is None:
            return {}
        value = self.policy.strict_json(raw, MAX_FLOOR_BYTES, 'developer history')
        self.policy.exact(value, ('schema', 'sources'), 'developer history')
        require(type(value['schema']) is int and value['schema'] == 1
                and type(value['sources']) is dict and len(value['sources']) <= MAX_FLOORS,
                'developer history is invalid')
        for source, row in value['sources'].items():
            require(type(source) is str and self.policy.HEX.fullmatch(source),
                    'developer history source is invalid')
            self.policy.exact(row, ('revision', 'sha256', 'version'), 'developer history row')
            self.policy.integer(row['revision'], 1, 'saved developer revision')
            require(type(row['sha256']) is str and self.policy.HEX.fullmatch(row['sha256'])
                    and self.policy.version(row['version'])[0], 'developer history row is invalid')
        return value['sources']

    def get(self, source):
        require(type(source) is str and self.policy.HEX.fullmatch(source), 'developer source is invalid')
        with self.store._walk(parts=FLOOR_PARTS) as directory:
            raw = None if directory is None else self.store._read(directory, FLOOR_NAME, MAX_FLOOR_BYTES)
        row = self._parse(raw).get(source)
        return None if row is None else self.policy.Floor(source, row['revision'], row['sha256'])

    def accept(self, identity):
        require(isinstance(identity, self.policy.MetadataIdentity) and identity.role == 'developer'
                and identity.component in self.policy.COMPONENTS
                and identity.namespace == self.policy.DEV_NAMESPACES[identity.component]
                and self.policy.version(identity.version)[0], 'developer admission identity is invalid')
        require(self.policy.HEX.fullmatch(identity.source_id)
                and self.policy.HEX.fullmatch(identity.raw_sha256), 'developer admission digest is invalid')
        self.policy.integer(identity.revision, 1, 'accepted developer revision')
        with self.store._walk(create=True, parts=FLOOR_PARTS) as directory:
            require(directory is not None, 'developer history parent is missing')
            with self.store._lock(directory):
                sources = self._parse(self.store._read(directory, FLOOR_NAME, MAX_FLOOR_BYTES))
                previous = sources.get(identity.source_id)
                if previous is not None:
                    require(identity.revision >= previous['revision'], 'developer revision went backwards')
                    require(identity.revision != previous['revision']
                            or identity.raw_sha256 == previous['sha256'],
                            'equal developer revision has different bytes')
                    if identity.revision == previous['revision']:
                        return
                else:
                    require(len(sources) < MAX_FLOORS, 'developer history capacity is exhausted')
                sources[identity.source_id] = {'revision': identity.revision,
                    'sha256': identity.raw_sha256, 'version': identity.version}
                raw = (json.dumps({'schema': 1, 'sources': sources}, sort_keys=True, indent=2) + '\n').encode()
                self.store._publish(directory, raw, FLOOR_NAME, MAX_FLOOR_BYTES)


def stable_fingerprints(policy, raw):
    require(type(raw) is bytes and 0 < len(raw) <= 128 * 1024, 'stable signer input is invalid')
    try:
        text = raw.decode('utf-8')
    except UnicodeError as exc:
        raise DeveloperError('stable signer input is not UTF-8') from exc
    result = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        tokens = shlex.shlex(line, posix=True)
        tokens.whitespace_split, tokens.commenters = True, ''
        try:
            tokens.get_token()  # Principals.
            key_type = tokens.get_token()
            require(type(key_type) is str and key_type, 'stable signer key type is missing')
            if key_type not in ('ssh-ed25519', 'ssh-rsa', 'ssh-dss') and not key_type.startswith(('ecdsa-', 'sk-', 'ssh-')):
                key_type = tokens.get_token()  # Optional OpenSSH options precede key type.
            wire = tokens.get_token() if key_type == 'ssh-ed25519' else None
        except ValueError as exc:
            raise DeveloperError('stable signer options are malformed') from exc
        # Keep legacy stable OpenSSH key types/options. Only plain ed25519 keys
        # could be reused as our plain developer key; reserve all such keys.
        if key_type == 'ssh-ed25519':
            require(wire, 'stable ed25519 signer is malformed')
            result.append(policy.decode_public_key(key_type + ' ' + wire).fingerprint)
    return tuple(result)


class Context:
    def __init__(self, policy, store, transport, component, stable_url, stable_signers,
                 stable_fetch, *, verifier=None):
        self.policy, self.store, self.transport_module = policy, store, transport
        self.signers, self.stable_fetch = stable_signers, stable_fetch
        self.reserved = stable_fingerprints(policy, stable_signers)
        self.snapshot = store.load(self.reserved, validate_dormant=False)
        self.selection = self.snapshot.policy.select(component, stable_url)
        self.verifier = verifier or transport.Verifier()
        self.floors = Floors(policy, store)
        self.private = (transport.HttpsTransport(policy, self.selection.endpoint, check=self.recheck)
                        if self.selection.endpoint is not None else None)
        self.identity = None
        self.accepted = False
        self.failed = False

    @contextmanager
    def _guard(self):
        require(not self.failed, 'developer context is invalidated')
        try:
            yield
        except BaseException:
            self.failed, self.identity, self.accepted = True, None, False
            raise

    @property
    def url(self):
        return self.selection.url

    @property
    def manual_only(self):
        return self.selection.manual_only

    def recheck(self):
        with self._guard():
            self.store.check(self.snapshot, self.reserved, validate_dormant=False)

    def fetch(self, url, limit, progress=None):
        with self._guard():
            return self._fetch(url, limit, progress)

    def _fetch(self, url, limit, progress):
        self.recheck()
        if self.identity is None:
            require(url in (self.url, self.url + '.sig'), 'payload fetch before channel authentication')
        elif url not in (self.url, self.url + '.sig'):
            require(self.accepted, 'payload fetch before full channel acceptance')
        if self.private is not None:
            same_origin = self.private.origin == (urlsplit(url).hostname, urlsplit(url).port or 443)
            if self.identity is None or self.identity.role == 'developer' or same_origin:
                return self.private.fetch(url, limit, progress)
            # A valid stable signature can mirror stable metadata on the private
            # server while retaining its public HTTPS payload URLs. This is not
            # a fallback after a developer verification/configuration failure.
        try:
            params = inspect.signature(self.stable_fetch).parameters
            has_progress = 'progress' in params
        except (TypeError, ValueError):
            has_progress = False
        raw = (self.stable_fetch(url, limit, progress=progress) if has_progress
               else self.stable_fetch(url, limit))
        self.recheck()
        return raw

    def _payload_chunks(self, url, limit, stable_chunks, optional=False):
        self.recheck()
        require(self.accepted, 'payload stream before full channel acceptance')
        require(type(limit) is int and 0 < limit <= 4 * 1024 ** 3, 'payload stream bound is invalid')
        same_origin = (self.private is not None and self.private.origin ==
                       (urlsplit(url).hostname, urlsplit(url).port or 443))
        if self.private is not None and (self.identity.role == 'developer' or same_origin):
            if optional:
                yield from self.private.chunks(url, limit, optional=True)
            else:
                yield from self.private.chunks(url, limit)
        else:
            total = 0
            try:
                for chunk in stable_chunks(url):
                    require(type(chunk) is bytes, 'payload stream returned invalid bytes')
                    total += len(chunk)
                    if optional and total > limit:
                        raise self.transport_module.OptionalPayloadInvalid('optional download exceeds its bound', len(chunk))
                    require(total <= limit, 'payload stream exceeds its bound')
                    yield chunk
            except urllib.error.HTTPError as exc:
                exc.close()
                if optional and exc.code in (404, 410):
                    raise self.transport_module.OptionalUnavailable('optional download is missing') from exc
                raise
            except urllib.error.URLError as exc:
                if optional and isinstance(exc.reason, TimeoutError):
                    raise self.transport_module.OptionalUnavailable('optional download timed out') from exc
                raise
            except TimeoutError as exc:
                if optional:
                    raise self.transport_module.OptionalUnavailable('optional download timed out') from exc
                raise
        self.recheck()

    def chunks(self, url, limit, stable_chunks):
        """Required payload; all failures invalidate this admitted source context."""
        with self._guard():
            yield from self._payload_chunks(url, limit, stable_chunks)

    def optional_chunks(self, url, limit, stable_chunks):
        """Same transport/source, with narrow missing/timeout optimization fallback.

        Catch INSIDE the guard, and recheck policy before surfacing the typed
        unavailable result. Never clear a failed context or suppress auth errors.
        """
        unavailable = None
        with self._guard():
            try:
                yield from self._payload_chunks(url, limit, stable_chunks, optional=True)
            except self.transport_module.OptionalUnavailable as exc:
                self.recheck()
                unavailable = exc
        if unavailable is not None:
            raise unavailable

    def verify(self, raw, signature):
        with self._guard():
            require(self.identity is None, 'developer context already authenticated a channel')
            return self._verify(raw, signature)

    def _verify(self, raw, signature):
        self.recheck()
        value = self.policy.strict_json(raw, self.policy.MAX_CHANNEL, 'channel')
        require(type(value) is dict, 'channel must be an object')
        role = self.selection.role_for_version(value.get('version'))
        component = self.selection.component
        if role == 'developer':
            signers = self.selection.endpoint.key.allowed_signers(component)
            principal, namespace = self.policy.DEV_PRINCIPAL, self.policy.DEV_NAMESPACES[component]
        else:
            signers = self.signers
            principal, namespace = self.policy.STABLE_PRINCIPAL, self.policy.STABLE_NAMESPACES[component]
        fingerprint = self.verifier.verify(raw, signature, signers, principal, namespace)
        first = self.policy.admit_verified_metadata(raw, self.selection, role, fingerprint)
        floor = self.floors.get(first.source_id) if role == 'developer' else None
        self.identity = self.policy.admit_verified_metadata(raw, self.selection, role, fingerprint, floor)
        self.recheck()
        return self.identity

    def accept(self):
        """Call only after full component channel/schema validation, under mutation lock."""
        with self._guard():
            require(self.identity is not None, 'channel has not been authenticated')
            self.recheck()
            if self.identity.role == 'developer':
                self.floors.accept(self.identity)
            self.accepted = True

    def origin(self):
        require(not self.failed and self.accepted, 'channel schema has not been accepted')
        return asdict(self.identity)
