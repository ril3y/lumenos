"""App packages (.lmapp) and the store index: strict parsing and signature checks.

Shared by the root apps helper (which admits packages) and the tests. No network input ever
names a path: member names are checked against a closed pattern and only ever used as keys.
Signatures are OpenSSH signatures checked with `ssh-keygen -Y verify` and a fixed namespace:
  lumenos-store  index.json, by a key in /usr/share/lumenos/apps/allowed_signers
  lumenos-app    files.json, by the publisher key the signed index lists
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

def _shared(name, file):
    """Load a sibling module once under a fixed name so every importer shares its classes."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


M = _shared('lumenos_apps_media', 'apps_media.py')
A = _shared('lumenos_apps_admission', 'apps_admission.py')

PACKAGE_MAX = 64 * 1024 * 1024
MEDIA_KINDS = {'audio': '.wav', 'video': '.mp4', 'overlay': '.png'}
MEMBERS_MAX = 64
META_MAX = 65536
NAME = re.compile(r'[a-z0-9][a-z0-9._-]{0,63}(/[a-z0-9][a-z0-9._-]{0,63}){0,3}')
APP_ID = re.compile(r'[a-z][a-z0-9-]{1,31}')
RESERVED_IDS = {'store', 'installed'}  # owner-page routes #apps/store, #apps/installed
MEDIA_ID = re.compile(r'[a-z][a-z0-9-]{0,23}')
TAB_ID = re.compile(r'[a-z][a-z0-9-]{0,23}')
PUBLISHER_ID = re.compile(r'[a-z][a-z0-9-]{1,31}')
VERSION = re.compile(r'(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})')
KEY = re.compile(r'ssh-ed25519 [A-Za-z0-9+/]{68}')
HEX = re.compile(r'[0-9a-f]{64}')
SSH_KEYGEN = '/usr/bin/ssh-keygen'

# v1 capabilities; the rest of docs/app-store.md §4.2 is refused until its broker exists.
CAPABILITIES = ('display:card', 'display:stage', 'media:play', 'panel')
KNOWN_CAPABILITIES = CAPABILITIES + ('display:ambient', 'media:library', 'presence:read', 'camera:preview',
                                     'camera:record', 'mic:record')
# Platform ceilings. volumeMax is enforced by scaling the app's PCM samples at install (the
# player gets only the scaled copy): an output ceiling relative to the system volume.
CEILINGS = {'stageMaxS': 15, 'volumeMax': 0.8, 'recordMaxS': 20, 'clipsMax': 50, 'capturesMB': 256,
            'captureBytesMax': 24 * 1024 * 1024}
CAMERA_LIMITS = ('recordMaxS', 'clipsMax', 'capturesMB', 'captureBytesMax')
# Exceptions (mirror-notes/contracts/apps-stage-camera-v1.md §1): each lifts exactly one platform condition and
# needs its base capability declared (and, at consent, granted). The canonical and only spellings.
EXCEPTIONS = {'stage-without-card': ('display:stage',), 'sound-without-card': ('media:play',),
              'camera-without-indicator': ('camera:preview', 'camera:record')}
# Tier 3 (docs/app-store.md §4.2): each is its own consent line, approved with the owner password re-entered.
TIER3_CAPABILITIES = ('display:stage', 'camera:preview', 'camera:record')
CONSENT_WORDING = 2
BLOCKS_V1 = {'media-grid': 'media:play', 'gallery': 'media:play', 'now-playing': 'media:play'}
BLOCKS_LATER = {'preview', 'record', 'recordings', 'arm', 'mirror-view', 'upload', 'settings', 'action'}
STORE_HOST = 'github.com'
STORE_PATH = '/ril3y/lumenos/releases/download/'


class PackageError(Exception):
    pass


def need(test, code):
    if not test:
        raise PackageError(code)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def text(value, low, high):
    return type(value) is str and low <= len(value) <= high and value == value.strip() and \
        all(ord(c) >= 32 and ord(c) != 127 and not 0x2028 <= ord(c) <= 0x202e and not 0x2066 <= ord(c) <= 0x2069 for c in value)


def strict_json(raw, limit=META_MAX):
    need(isinstance(raw, bytes) and 0 < len(raw) <= limit, 'app_json_invalid')

    def pairs(rows):
        out = {}
        for k, v in rows:
            need(k not in out, 'app_json_invalid')
            out[k] = v
        return out

    def constant(_):
        raise PackageError('app_json_invalid')
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, UnicodeError, RecursionError):
        raise PackageError('app_json_invalid') from None
    need(type(value) is dict, 'app_json_invalid')
    return value


# ---------------------------------------------------------------- ustar

def _octal(field):
    field = field.rstrip(b'\0 ')
    need(re.fullmatch(rb'[0-7]{1,11}', field or b'0') is not None, 'package_tar_invalid')
    return int(field or b'0', 8)


def read_tar(blob):
    """Strict ustar -> {name: bytes}: regular files only, no duplicates, closed names."""
    need(isinstance(blob, bytes) and 1024 <= len(blob) <= PACKAGE_MAX and len(blob) % 512 == 0, 'package_size')
    members, pos = {}, 0
    while True:
        need(pos + 512 <= len(blob), 'package_tar_invalid')
        head = blob[pos:pos + 512]
        if head == bytes(512):
            need(all(b == 0 for b in blob[pos:]) and len(blob) - pos >= 1024, 'package_tar_trailer')
            break
        stored = _octal(head[148:156])
        need(stored == sum(head[:148]) + 256 + sum(head[156:]), 'package_tar_checksum')
        need(head[257:263] == b'ustar\x00' and head[263:265] == b'00', 'package_tar_not_ustar')
        need(head[156:157] in (b'0', b'\0'), 'package_member_not_file')
        name = head[0:100].split(b'\0', 1)[0]
        prefix = head[345:500].split(b'\0', 1)[0]
        name = (prefix + b'/' + name) if prefix else name
        try:
            name = name.decode('ascii')
        except UnicodeError:
            raise PackageError('package_member_name') from None
        need(NAME.fullmatch(name) is not None and '..' not in name, 'package_member_name')
        need(name not in members, 'package_member_duplicate')
        need(len(members) < MEMBERS_MAX, 'package_too_many_members')
        size = _octal(head[124:136])
        start = pos + 512
        need(start + size <= len(blob), 'package_tar_invalid')
        members[name] = blob[start:start + size]
        pos = start + (size + 511) // 512 * 512
    return members


# ---------------------------------------------------------------- signatures

def verify_signature(data, signature, key, principal, namespace, ssh_keygen=SSH_KEYGEN):
    """True only if `signature` is a valid OpenSSH signature over data by key in namespace."""
    need(KEY.fullmatch(key or '') is not None and re.fullmatch(r'[a-z][a-z0-9-]{1,31}', principal), 'signature_key_invalid')
    need(namespace in ('lumenos-store', 'lumenos-app'), 'signature_namespace')
    need(isinstance(signature, bytes) and 0 < len(signature) <= 4096 and signature.startswith(b'-----BEGIN SSH SIGNATURE-----'), 'signature_invalid')
    with tempfile.TemporaryDirectory(prefix='lumenos-apps-sig-') as tmp:
        signers, sig = Path(tmp, 'allowed_signers'), Path(tmp, 'data.sig')
        signers.write_text('%s namespaces="%s" %s\n' % (principal, namespace, key))
        sig.write_bytes(signature)
        result = subprocess.run([ssh_keygen, '-Y', 'verify', '-f', str(signers), '-I', principal, '-n', namespace, '-s', str(sig)],
                                input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20,
                                env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    need(result.returncode == 0, 'signature_invalid')
    return True


def allowed_store_keys(path):
    """The store keys from an allowed_signers file: [(principal, key)] for lumenos-store only."""
    out = []
    for line in Path(path).read_text('ascii').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        m = re.fullmatch(r'([a-z][a-z0-9-]{1,31}) namespaces="([a-z,-]+)" (ssh-ed25519 [A-Za-z0-9+/]{68})(?: .*)?', line)
        need(m is not None, 'store_signers_invalid')
        if 'lumenos-store' in m.group(2).split(','):
            out.append((m.group(1), m.group(3)))
    need(out, 'store_signers_missing')
    return out


# ---------------------------------------------------------------- manifest and panel

def parse_manifest(raw):
    m = strict_json(raw)
    allowed = {'schema', 'id', 'name', 'description', 'version', 'revision', 'publisher', 'platform_api', 'privacy',
               'capabilities', 'exceptions', 'limits', 'media', 'panel'}
    need(set(m) <= allowed and {'schema', 'id', 'name', 'description', 'version', 'revision', 'publisher',
                                'platform_api', 'capabilities'} <= set(m), 'app_manifest_fields')
    need(type(m['schema']) is int and m['schema'] == 2, 'app_manifest_schema')
    need(type(m['id']) is str and APP_ID.fullmatch(m['id']) is not None and m['id'] not in RESERVED_IDS, 'app_id_invalid')
    need(text(m['name'], 1, 32) and text(m['description'], 1, 200), 'app_manifest_text')
    need(type(m['version']) is str and VERSION.fullmatch(m['version']) is not None, 'app_version_invalid')
    need(type(m['revision']) is int and 1 <= m['revision'] <= 2 ** 31, 'app_revision_invalid')
    p = m['publisher']
    need(type(p) is dict and set(p) == {'id', 'name'} and type(p['id']) is str and PUBLISHER_ID.fullmatch(p['id'])
         and text(p['name'], 1, 40), 'app_publisher_invalid')
    need(m['platform_api'] == {'app_api': [2, 2]}, 'app_api_unsupported')
    need(m.get('privacy', 'high') in ('low', 'medium', 'high', 'very-high'), 'app_privacy_invalid')
    caps = m['capabilities']
    need(type(caps) is list and 1 <= len(caps) <= 16 and len(set(caps)) == len(caps) and all(type(c) is str for c in caps), 'app_capabilities_invalid')
    for cap in caps:
        need(cap in KNOWN_CAPABILITIES, 'app_capability_unknown')
        need(cap in CAPABILITIES, 'app_capability_unavailable')
    exceptions = m.get('exceptions', [])
    # Element types first: set() of a list/dict element would raise TypeError instead of refusing.
    need(type(exceptions) is list and len(exceptions) <= len(EXCEPTIONS) and all(type(e) is str for e in exceptions)
         and len(set(exceptions)) == len(exceptions)
         and all(e in EXCEPTIONS and any(c in caps for c in EXCEPTIONS[e]) for e in exceptions),
         'app_exception_invalid')
    m['exceptions'] = list(exceptions)
    limits = m.get('limits', {})
    need(type(limits) is dict and set(limits) <= set(CEILINGS), 'app_limits_invalid')
    for key, value in limits.items():
        need(type(value) in (int, float) and 0 < value <= (CEILINGS['captureBytesMax'] * 4 if key == 'captureBytesMax' else 10 ** 6), 'app_limits_invalid')
    need('display:stage' not in caps or 'stageMaxS' in limits, 'app_limits_invalid')
    need('camera:record' not in caps or all(k in limits for k in CAMERA_LIMITS), 'app_limits_invalid')
    need(all(type(limits[k]) is int for k in ('clipsMax', 'capturesMB', 'captureBytesMax') if k in limits), 'app_limits_invalid')
    need(not set(limits) & set(CAMERA_LIMITS) or 'camera:record' in caps, 'app_limits_invalid')
    m['requested_limits'] = dict(limits)
    # Clamp to platform ceilings: the consent screen shows the clamped numbers.
    m['limits'] = {k: min(v, CEILINGS[k]) for k, v in limits.items()}
    media = m.get('media', {'bundled': []})
    need(type(media) is dict and set(media) == {'bundled'} and type(media['bundled']) is list and len(media['bundled']) <= 32, 'app_media_invalid')
    seen, files = set(), set()
    for row in media['bundled']:
        need(type(row) is dict and {'id', 'kind', 'file', 'title'} <= set(row) <= {'id', 'kind', 'file', 'title', 'seconds', 'poster', 'sound'}, 'app_media_invalid')
        need(type(row['id']) is str and MEDIA_ID.fullmatch(row['id']) is not None and row['id'] not in seen, 'app_media_invalid')
        need(type(row['kind']) is str and row['kind'] in MEDIA_KINDS and text(row['title'], 1, 40), 'app_media_invalid')
        suffix = MEDIA_KINDS[row['kind']]
        # An overlay is a still image for full-screen video: no poster, no duration, needs the stage.
        need(row['kind'] != 'overlay' or ({'poster', 'seconds'}.isdisjoint(row) and 'display:stage' in caps), 'app_media_invalid')
        for key in ('file', 'poster'):
            if key in row:
                need(type(row[key]) is str and NAME.fullmatch(row[key]) is not None and row[key].startswith('media/') and row[key] not in files, 'app_media_invalid')
                files.add(row[key])
        need(row['file'].endswith(suffix), 'app_media_invalid')
        need('poster' not in row or row['poster'].endswith(('.webp', '.jpg')), 'app_media_invalid')
        need('seconds' not in row or (type(row['seconds']) in (int, float) and 0 < row['seconds'] <= 3600), 'app_media_invalid')
        seen.add(row['id'])
    # A video's companion sound: a bundled audio id of this same app. The browser stage plays the picture
    # muted and this sound through the audio path; a video without one is admitted but cannot be staged.
    audio = {row['id'] for row in media['bundled'] if row['kind'] == 'audio'}
    need(all(row['kind'] == 'video' and type(row['sound']) is str and row['sound'] in audio
             for row in media['bundled'] if 'sound' in row), 'app_media_invalid')
    need(not media['bundled'] or 'media:play' in caps, 'app_capability_missing')
    need(not any(r['kind'] == 'audio' for r in media['bundled']) or 'volumeMax' in m['limits'], 'app_limits_invalid')
    need(('panel' in m) == ('panel' in caps), 'app_panel_mismatch')
    need('panel' not in m or m['panel'] == 'panel.json', 'app_panel_invalid')
    m['media'] = media
    return m


def parse_panel(raw, manifest):
    p = strict_json(raw)
    need(set(p) == {'schema', 'tabs'} and type(p['schema']) is int and p['schema'] == 1, 'app_panel_invalid')
    tabs = p['tabs']
    need(type(tabs) is list and 1 <= len(tabs) <= 6, 'app_panel_invalid')
    ids, media_ids = set(), {row['id'] for row in manifest['media']['bundled']}
    for tab in tabs:
        need(type(tab) is dict and set(tab) == {'id', 'label', 'blocks'}, 'app_panel_invalid')
        need(type(tab['id']) is str and TAB_ID.fullmatch(tab['id']) is not None and tab['id'] not in ids and text(tab['label'], 1, 24), 'app_panel_invalid')
        ids.add(tab['id'])
        need(type(tab['blocks']) is list and 1 <= len(tab['blocks']) <= 8, 'app_panel_invalid')
        for block in tab['blocks']:
            need(type(block) is dict and type(block.get('type')) is str, 'app_panel_invalid')
            kind = block['type']
            need(kind in BLOCKS_V1 or kind in BLOCKS_LATER, 'app_panel_block_unknown')
            need(kind in BLOCKS_V1, 'app_panel_block_unavailable')
            need(BLOCKS_V1[kind] in manifest['capabilities'], 'app_capability_missing')
            if kind == 'media-grid':
                need(set(block) == {'type', 'media'} and type(block['media']) is list and 1 <= len(block['media']) <= 32
                     and len(set(block['media'])) == len(block['media']) and all(x in media_ids for x in block['media']), 'app_panel_invalid')
            else:
                need(set(block) == {'type'}, 'app_panel_invalid')
    return p


# ---------------------------------------------------------------- package admission

def admit(blob, publisher_key, publisher_id, expect=None, ssh_keygen=SSH_KEYGEN, admission=None):
    """Verify and admit one package. `expect` is the store index entry (sha256,
    declaration_sha256, id, version, revision, publisher). Returns
    {'digest','declaration','manifest','panel','files':{name:bytes},'media':{id:{...}}}.
    """
    # Video and overlay media are parsed by `admission`: the helper passes the sandboxed worker's client;
    # the default runs in-process, for publisher tools and tests.
    admission = admission or A.LocalAdmission()
    digest = sha256(blob)
    if expect is not None:
        need(len(blob) == expect['bytes'] and digest == expect['sha256'], 'package_digest_mismatch')
    members = read_tar(blob)
    need('files.json' in members and 'files.json.sig' in members and 'app.json' in members, 'package_metadata_missing')
    verify_signature(members['files.json'], members['files.json.sig'], publisher_key, publisher_id, 'lumenos-app', ssh_keygen)
    listing = strict_json(members['files.json'])
    need(set(listing) == {'schema', 'files'} and listing['schema'] == 1 and type(listing['files']) is dict, 'package_files_invalid')
    need(set(members) == set(listing['files']) | {'files.json', 'files.json.sig'}, 'package_member_set')
    for name, row in listing['files'].items():
        need(type(row) is dict and set(row) == {'bytes', 'sha256'} and type(row['bytes']) is int and type(row['sha256']) is str
             and HEX.fullmatch(row['sha256']) is not None, 'package_files_invalid')
        need(len(members[name]) == row['bytes'] and sha256(members[name]) == row['sha256'], 'package_file_digest')
    manifest = parse_manifest(members['app.json'])
    declaration = sha256(members['app.json'])
    need(manifest['publisher']['id'] == publisher_id, 'package_publisher_mismatch')
    if expect is not None:
        need(declaration == expect['declaration_sha256'], 'package_declaration_mismatch')
        need((manifest['id'], manifest['version'], manifest['revision'], publisher_id) ==
             (expect['id'], expect['version'], expect['revision'], expect['publisher']), 'package_index_mismatch')
        # What the store showed must be what the package declares.
        need((expect['title'], expect['summary'], expect['capabilities'], expect['limits'], expect.get('exceptions', [])) ==
             (manifest['name'], manifest['description'], manifest['capabilities'], manifest['requested_limits'], manifest['exceptions']),
             'package_index_mismatch')
    need('panel' not in manifest or 'panel.json' in members, 'package_member_set')
    panel = parse_panel(members['panel.json'], manifest) if 'panel' in manifest else None
    need('panel' in manifest or 'panel.json' not in members, 'package_member_set')
    referenced = {'app.json'} | ({'panel.json'} if panel else set())
    stage_max = manifest['limits'].get('stageMaxS', CEILINGS['stageMaxS'])
    media = {}
    for row in manifest['media']['bundled']:
        need(row['file'] in members, 'package_media_missing')
        data, item = members[row['file']], {'id': row['id'], 'kind': row['kind'], 'title': row['title'], 'file': row['file']}
        try:
            if row['kind'] == 'audio':
                item['seconds'] = M.wav_seconds(data)
                need(item['seconds'] <= stage_max + 1e-9, 'app_media_refused:%s:audio_too_long' % row['id'])
                item['stream'] = M.scaled_wav(data, manifest['limits']['volumeMax'])
            elif row['kind'] == 'video':
                item['seconds'], item['frames'], item['stream'] = admission.video(data, stage_max)
            else:  # overlay: drawn over full-screen app video (stage slices); stored decoded, not playable
                item['stream'] = admission.overlay(data)
            if 'poster' in row:
                need(row['poster'] in members, 'package_media_missing')
                item['poster'], item['poster_type'] = row['poster'], M.check_poster(members[row['poster']])
                referenced.add(row['poster'])
        except M.Unqualified as exc:
            raise PackageError('app_media_unqualified:%s:%s' % (row['id'], exc)) from None
        except M.MediaError as exc:
            raise PackageError('app_media_refused:%s:%s' % (row['id'], exc)) from None
        except A.AdmissionUnavailable:
            raise PackageError('app_admission_unavailable') from None
        need('seconds' not in row or abs(row['seconds'] - item['seconds']) <= 0.5, 'app_media_refused:%s:seconds_mismatch' % row['id'])
        referenced.add(row['file'])
        if 'sound' in row:
            item['sound'] = row['sound']
        media[row['id']] = item
    for media_id, item in media.items():
        # Measured lengths, not declared ones: the sound may never outlast its picture.
        need('sound' not in item or media[item['sound']]['seconds'] <= item['seconds'] + 1e-9,
             'app_media_refused:%s:sound_too_long' % media_id)
    need(referenced == set(listing['files']), 'package_member_set')
    return {'digest': digest, 'declaration': declaration, 'manifest': manifest, 'panel': panel,
            'files': {n: members[n] for n in referenced}, 'media': media}


# ---------------------------------------------------------------- store index

def parse_index(raw):
    idx = strict_json(raw, 1024 * 1024)
    need(set(idx) == {'schema', 'store', 'revision', 'publishers', 'apps'} and idx['schema'] == 1 and idx['store'] == 'lumenos', 'store_index_invalid')
    need(type(idx['revision']) is int and 1 <= idx['revision'] <= 2 ** 53, 'store_index_invalid')
    pubs = idx['publishers']
    need(type(pubs) is dict and 1 <= len(pubs) <= 64, 'store_index_invalid')
    for pid, key in pubs.items():
        need(PUBLISHER_ID.fullmatch(pid) is not None and type(key) is str and KEY.fullmatch(key) is not None, 'store_index_invalid')
    apps, ids = idx['apps'], set()
    need(type(apps) is list and len(apps) <= 256, 'store_index_invalid')
    fields = {'id', 'version', 'revision', 'publisher', 'url', 'bytes', 'sha256', 'declaration_sha256', 'title', 'summary', 'capabilities', 'limits'}
    optional = {'exceptions'}
    for row in apps:
        need(type(row) is dict and fields <= set(row) <= fields | optional, 'store_index_invalid')
        exc = row.get('exceptions', [])
        need(type(exc) is list and all(type(e) is str for e in exc) and len(set(exc)) == len(exc)
             and all(e in EXCEPTIONS for e in exc), 'store_index_invalid')
        need(type(row['id']) is str and APP_ID.fullmatch(row['id']) is not None and row['id'] not in RESERVED_IDS and row['id'] not in ids, 'store_index_invalid')
        ids.add(row['id'])
        need(type(row['version']) is str and VERSION.fullmatch(row['version']) is not None and type(row['revision']) is int and row['revision'] >= 1, 'store_index_invalid')
        need(row['publisher'] in pubs, 'store_publisher_unknown')
        need(type(row['bytes']) is int and 1024 <= row['bytes'] <= PACKAGE_MAX, 'store_index_invalid')
        need(all(type(row[k]) is str and HEX.fullmatch(row[k]) is not None for k in ('sha256', 'declaration_sha256')), 'store_index_invalid')
        need(text(row['title'], 1, 32) and text(row['summary'], 1, 200), 'store_index_invalid')
        need(type(row['capabilities']) is list and all(type(c) is str and c in KNOWN_CAPABILITIES for c in row['capabilities']), 'store_index_invalid')
        need(type(row['limits']) is dict and set(row['limits']) <= set(CEILINGS) and all(type(v) in (int, float) for v in row['limits'].values()), 'store_index_invalid')
        url = urlsplit(row['url']) if type(row['url']) is str else None
        expected = '%sapp-%s-%s/%s-%s.lmapp' % (STORE_PATH, row['id'], row['version'], row['id'], row['version'])
        need(url is not None and url.scheme == 'https' and url.netloc == STORE_HOST and url.path == expected
             and not url.query and not url.fragment, 'store_url_refused')
    return idx
