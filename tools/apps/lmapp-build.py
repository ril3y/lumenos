#!/usr/bin/env python3
"""Build or check a LumenOS app package (.lmapp).

Build:
  python3 -I tools/apps/lmapp-build.py apps/boo --key ~/keys/lumenos-app --out boo-1.0.0.lmapp

Check a package the way a Mirror would check its envelope (signature, files.json, members):
  python3 -I tools/apps/lmapp-build.py --verify-only boo-1.0.0.lmapp \
      --allowed-signers allowed_signers --publisher lumenos

A package is a ustar archive holding exactly app.json, panel.json (if the app has one),
files.json, files.json.sig and the media the manifest names. files.json lists the size and
sha256 of every member except itself and the signature; files.json.sig is
`ssh-keygen -Y sign -n lumenos-app` over files.json. The archive is deterministic: sorted
names, mtime 0, uid/gid 0, empty owner names, mode 0644, regular files only.

This tool checks the envelope and the media file list only. The device's strict manifest,
panel and media admission rules live in services/lumenos-control/server/apps_policy.py.
Pure stdlib (Python 3.11+); needs ssh-keygen for signing and verifying.
"""
import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

NAMESPACE = 'lumenos-app'
MAX_MEMBERS = 64
MAX_BYTES = 64 * 1024 * 1024
NAME_RE = re.compile(r'[a-z0-9][a-z0-9._/-]*')
# What the Mirror accepts (apps_package.py): up to 4 segments, each alphanumeric-first, <= 64.
SEGMENTS_RE = re.compile(r'[a-z0-9][a-z0-9._-]{0,63}(/[a-z0-9][a-z0-9._-]{0,63}){0,3}')
META = ('files.json', 'files.json.sig')
BLOCK = 512


class PackageError(Exception):
    pass


def canonical(obj):
    return (json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True) + '\n').encode()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def strict_json(data, what):
    def no_dups(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise PackageError('%s: duplicate key' % what)
        return dict(pairs)
    def no_constants(name):
        raise PackageError('%s: %s is not allowed' % (what, name))
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=no_dups, parse_constant=no_constants)
    except (UnicodeDecodeError, ValueError) as exc:
        raise PackageError('%s: not valid JSON (%s)' % (what, exc)) from None


def check_name(name):
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or not SEGMENTS_RE.fullmatch(name) \
            or '..' in name:
        raise PackageError('bad member name %r' % (name,))
    return name


def check_member_set(names):
    if len(names) != len(set(names)):
        raise PackageError('duplicate member')
    if len(names) > MAX_MEMBERS:
        raise PackageError('more than %d members' % MAX_MEMBERS)
    for n in names:
        check_name(n)


# ---------------------------------------------------------------- source side

def payload_names(app):
    """Files the manifest says belong in the package, besides app.json."""
    names = []
    panel = app.get('panel')
    if panel is not None:
        if panel != 'panel.json':
            raise PackageError('app.json "panel" must be "panel.json"')
        names.append('panel.json')
    media = app.get('media', {})
    if not isinstance(media, dict) or not isinstance(media.get('bundled', []), list):
        raise PackageError('app.json "media" must be {"bundled": [...]}')
    for item in media.get('bundled', []):
        if not isinstance(item, dict):
            raise PackageError('media entry is not an object')
        for key in ('file', 'poster'):
            if key in item:
                path = check_name(item[key])
                if not path.startswith('media/'):
                    raise PackageError('media %r: %s must live under media/' % (item.get('id'), key))
                names.append(path)
    return names


def read_source(src):
    src = Path(src)
    app_bytes = (src / 'app.json').read_bytes()
    app = strict_json(app_bytes, 'app.json')
    if not isinstance(app, dict) or app.get('schema') != 2:
        raise PackageError('app.json must be an object with "schema": 2')
    for key in ('id', 'version'):
        if not isinstance(app.get(key), str) or not NAME_RE.fullmatch(app[key]):
            raise PackageError('app.json %r missing or malformed' % key)
    files = {'app.json': app_bytes}
    for name in payload_names(app):
        path = src / name
        if path.is_symlink() or not path.is_file():
            raise PackageError('%s: missing or not a regular file' % name)
        if name in files:
            raise PackageError('%s named twice in app.json' % name)
        files[name] = path.read_bytes()
    if (src / 'panel.json').exists() and 'panel.json' not in files:
        raise PackageError('panel.json exists but app.json has no "panel"')
    return app, files


def files_json(files):
    return canonical({'schema': 1, 'files': {n: {'bytes': len(d), 'sha256': sha256(d)}
                                             for n, d in sorted(files.items())}})


def ssh_sign(key, data, namespace):
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / 'blob'
        target.write_bytes(data)
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(target)],
                       check=True, stdin=subprocess.DEVNULL, capture_output=True)
        return (Path(tmp) / 'blob.sig').read_bytes()


def ssh_verify(allowed_signers, identity, namespace, data, sig):
    with tempfile.TemporaryDirectory() as tmp:
        sig_path = Path(tmp) / 'sig'
        sig_path.write_bytes(sig)
        proc = subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', str(allowed_signers), '-I', identity,
                               '-n', namespace, '-s', str(sig_path)], input=data, capture_output=True)
        return proc.returncode == 0


def write_tar(members):
    """members: {name: bytes}. Deterministic ustar bytes."""
    check_member_set(list(members))
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(members):
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(members[name]), 0, 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            info.type = tarfile.REGTYPE
            tar.addfile(info, io.BytesIO(members[name]))
    return buf.getvalue()


def build(src, key, out):
    app, files = read_source(src)
    if sum(len(d) for d in files.values()) > MAX_BYTES:
        raise PackageError('payload over 64 MiB')
    manifest = files_json(files)
    members = dict(files)
    members['files.json'] = manifest
    members['files.json.sig'] = ssh_sign(key, manifest, NAMESPACE)
    data = write_tar(members)
    if len(data) > MAX_BYTES:
        raise PackageError('package over 64 MiB')
    out = Path(out)
    out.write_bytes(data)
    return {'file': str(out), 'id': app['id'], 'version': app['version'], 'bytes': len(data),
            'sha256': sha256(data), 'declaration_sha256': sha256(files['app.json'])}


# ---------------------------------------------------------------- package side

def _octal(field, what):
    text = field.rstrip(b'\0 ').lstrip(b' ')
    if not text or not re.fullmatch(rb'[0-7]+', text):
        raise PackageError('bad %s field' % what)
    return int(text, 8)


def read_ustar(data):
    """Strict ustar reader: regular files only, checksums checked, no pax/gnu extensions.
    Returns {name: bytes} in archive order."""
    if len(data) > MAX_BYTES + 128 * BLOCK:
        raise PackageError('package over 64 MiB')
    members, names, pos, total = {}, [], 0, 0
    while True:
        header = data[pos:pos + BLOCK]
        if len(header) < BLOCK:
            raise PackageError('truncated archive')
        if header == b'\0' * BLOCK:
            if data[pos + BLOCK:pos + 2 * BLOCK] != b'\0' * BLOCK or data[pos:].strip(b'\0'):
                raise PackageError('bad end of archive')
            break
        if header[257:265] != b'ustar\x0000':
            raise PackageError('not a plain ustar header')
        stored = _octal(header[148:156], 'checksum')
        if stored != sum(header[:148]) + 8 * 32 + sum(header[156:]):
            raise PackageError('header checksum mismatch')
        if header[156:157] not in (b'0', b'\0'):
            raise PackageError('member is not a regular file')
        name = header[0:100].split(b'\0', 1)[0]
        prefix = header[345:500].split(b'\0', 1)[0]
        try:
            name = ((prefix + b'/' if prefix else b'') + name).decode('ascii')
        except UnicodeDecodeError:
            raise PackageError('non-ASCII member name') from None
        check_name(name)
        if name in members:
            raise PackageError('duplicate member %s' % name)
        size = _octal(header[124:136], 'size')
        total += size
        if total > MAX_BYTES:
            raise PackageError('package over 64 MiB')
        body = data[pos + BLOCK:pos + BLOCK + size]
        if len(body) != size:
            raise PackageError('truncated member %s' % name)
        members[name] = body
        names.append(name)
        if len(names) > MAX_MEMBERS:
            raise PackageError('more than %d members' % MAX_MEMBERS)
        pos += BLOCK + (size + BLOCK - 1) // BLOCK * BLOCK
    return members


def verify(package_bytes, allowed_signers, publisher):
    members = read_ustar(package_bytes)
    for name in META + ('app.json',):
        if name not in members:
            raise PackageError('missing %s' % name)
    listing = strict_json(members['files.json'], 'files.json')
    if not isinstance(listing, dict) or set(listing) != {'schema', 'files'} or listing['schema'] != 1 \
            or not isinstance(listing['files'], dict):
        raise PackageError('files.json is not {"schema":1,"files":{...}}')
    if not ssh_verify(allowed_signers, publisher, NAMESPACE, members['files.json'], members['files.json.sig']):
        raise PackageError('files.json.sig does not verify for %s in namespace %s' % (publisher, NAMESPACE))
    listed = listing['files']
    if set(listed) & set(META):
        raise PackageError('files.json lists itself or its signature')
    if set(members) != set(listed) | set(META):
        extra = sorted(set(members) - set(listed) - set(META))
        missing = sorted(set(listed) - set(members))
        raise PackageError('member set mismatch: extra %s missing %s' % (extra, missing))
    for name, row in listed.items():
        if not isinstance(row, dict) or set(row) != {'bytes', 'sha256'}:
            raise PackageError('files.json row for %s malformed' % name)
        if row['bytes'] != len(members[name]) or row['sha256'] != sha256(members[name]):
            raise PackageError('%s does not match files.json' % name)
    app = strict_json(members['app.json'], 'app.json')
    pub = app.get('publisher') if isinstance(app, dict) else None
    if not isinstance(pub, dict) or pub.get('id') != publisher:
        raise PackageError('app.json publisher.id is not %s' % publisher)
    if sorted(payload_names(app) + ['app.json']) != sorted(listed):
        raise PackageError('package members differ from what app.json names')
    return {'id': app.get('id'), 'version': app.get('version'), 'bytes': len(package_bytes),
            'sha256': sha256(package_bytes), 'declaration_sha256': sha256(members['app.json']),
            'members': sorted(members)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('src', nargs='?', help='app source folder holding app.json')
    parser.add_argument('--key', help='publisher private key (ssh-ed25519)')
    parser.add_argument('--out', help='package to write, e.g. boo-1.0.0.lmapp')
    parser.add_argument('--verify-only', metavar='FILE', help='check an existing package instead of building')
    parser.add_argument('--allowed-signers', help='allowed_signers file for --verify-only')
    parser.add_argument('--publisher', help='publisher id (signer identity) for --verify-only')
    args = parser.parse_args(argv)
    try:
        if args.verify_only:
            if not (args.allowed_signers and args.publisher):
                parser.error('--verify-only needs --allowed-signers and --publisher')
            result = verify(Path(args.verify_only).read_bytes(), args.allowed_signers, args.publisher)
            print('ok %s %s' % (result['id'], result['version']))
        else:
            if not (args.src and args.key and args.out):
                parser.error('building needs SRC_DIR, --key and --out')
            result = build(args.src, args.key, args.out)
            print('built %s (%d bytes)' % (result['file'], result['bytes']))
        print('sha256 %s' % result['sha256'])
        print('declaration_sha256 %s' % result['declaration_sha256'])
    except (PackageError, OSError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, 'stderr', None)
        print('refused: %s%s' % (exc, (': ' + detail.decode(errors='replace').strip()) if detail else ''),
              file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
