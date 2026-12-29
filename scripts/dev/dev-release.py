#!/usr/bin/env python3
"""Build, sign and publish one LumenOS UI developer build into a served directory.

    scripts/dev/dev-release.py ui --ui-source ../lumenos-ui --version 0.7.0-dev.20261228.1 \
        --revision 1 --server https://192.168.1.50:8443/ --dest ~/lumenos-dev/served \
        --key ~/.config/lumenos-dev/dev-ed25519

Host-only. It runs lumenos-ui's own release tools (build.py, channel.py --channel dev,
sign.sh --dev), verifies the signature as the Mirror will (principal lumenos-development,
namespace lumenos-update-dev), then publishes per docs/developer-channel-layout.md:
the immutable build directory and revision directory first, then one atomic rename of
ui/current. It never deletes or overwrites anything under the destination: the same
version or revision with different bytes is refused, identical bytes are a no-op.

Refuses: a key that is one of the official release keys, a key or source tree inside the
destination, a destination that is not empty and has no marker, lower revisions, and
non-ed25519 keys. The private key is only ever passed to ssh-keygen by path.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[2]
STABLE_SIGNERS = (REPO / 'services/lumenos-update/allowed_signers', REPO / 'release/allowed_signers')
MARKER = '.lumenos-dev-channel'
MARKER_BODY = b'{"schema":1}\n'
DEV_PRINCIPAL = 'lumenos-development'
DEV_NAMESPACE = 'lumenos-update-dev'
MAX_REVISION = 9007199254740991
VERSION_RE = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)-dev\.([0-9]{8})\.([1-9][0-9]*)')
REVISION_RE = re.compile(r'[1-9][0-9]{0,15}')
KEY_RE = re.compile(r'ssh-ed25519 ([A-Za-z0-9+/]+={0,2})(?: .*)?')


class Refused(Exception):
    """A publish the tool will not do; the message is for the developer."""


# ---------------------------------------------------------------- inputs

def check_version(value):
    m = VERSION_RE.fullmatch(value)
    if not m:
        raise Refused('version must be X.Y.Z-dev.YYYYMMDD.N, like 0.7.0-dev.20261228.1')
    d = m.group(4)
    try:
        datetime.date(int(d[:4]), int(d[4:6]), int(d[6:]))
    except ValueError:
        raise Refused('version date is not a real date: ' + d) from None
    return value


def check_revision(value):
    if type(value) is not int or not 1 <= value <= MAX_REVISION:
        raise Refused('revision must be an integer from 1 to %d' % MAX_REVISION)
    return value


def check_server(value):
    """https://host[:port]/ : the origin the Mirror is told to use, nothing after the slash."""
    parts = urlsplit(value)
    if (parts.scheme != 'https' or not value.startswith('https://') or not parts.hostname
            or parts.username or parts.password or parts.query or parts.fragment
            or parts.path != '/' or not value.isascii() or any(c.isspace() for c in value)):
        raise Refused('--server must be https://HOST[:PORT]/ with nothing after the slash')
    return value


def public_key(key_path):
    """The key's 'ssh-ed25519 BASE64' line, derived by ssh-keygen; refuses other key types."""
    if key_path.is_symlink() or not key_path.is_file():
        raise Refused('developer key must be a regular file: %s' % key_path)
    out = subprocess.run(['ssh-keygen', '-y', '-f', str(key_path)], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=30)
    m = KEY_RE.fullmatch(out.stdout.strip()) if out.returncode == 0 else None
    if not m:
        raise Refused('developer key must be an unencrypted ed25519 OpenSSH private key')
    return 'ssh-ed25519 ' + m.group(1)


def stable_key_bodies(paths):
    """Every ed25519 key body in the official allowed_signers files. A file that cannot be
    read, or no key at all, refuses: this check must never pass by finding nothing."""
    bodies = set()
    for path in paths:
        try:
            with open(path, encoding='ascii') as f:
                text = f.read(1 << 20)
        except (OSError, UnicodeError) as exc:
            raise Refused('cannot read official signers %s: %s' % (path, exc)) from None
        for line in text.splitlines():
            bodies.update(re.findall(r'ssh-ed25519 ([A-Za-z0-9+/]+={0,2})', line))
    if not bodies:
        raise Refused('no official release key found to compare against')
    return bodies


def check_not_release_key(pub, signer_files):
    if pub.split()[1] in stable_key_bodies(signer_files):
        raise Refused('that is an official release key; developer builds need their own key')


def inside(path, root):
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def check_layout(dest, key, ui_source):
    for name, path in (('developer key', key), ('UI source', ui_source)):
        if inside(path, dest):
            raise Refused('%s must not be inside the served directory' % name)
    if inside(dest, ui_source) or inside(dest, REPO):
        raise Refused('the served directory must not be inside a source tree')
    if dest.resolve() == key.parent.resolve():
        raise Refused('the served directory must not be the key directory')


def open_destination(dest, init):
    """The served root: an existing marked root, or (with --init) a new or empty directory."""
    marker = dest / MARKER
    if marker.exists():
        if marker.is_symlink() or marker.read_bytes() != MARKER_BODY:
            raise Refused('served directory marker is not ours: %s' % marker)
        return
    if dest.exists() and (dest.is_symlink() or not dest.is_dir() or any(dest.iterdir())):
        raise Refused('%s is not a LumenOS developer channel and is not empty; refusing to write there' % dest)
    if not init:
        raise Refused('%s is not a developer channel yet; pass --init to create it' % dest)
    dest.mkdir(mode=0o755, parents=True, exist_ok=True)
    write_new(marker, MARKER_BODY)


# ---------------------------------------------------------------- build and sign

def run(cmd, **kw):
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600, **kw)
    if result.returncode != 0:
        raise Refused('%s failed:\n%s' % (Path(cmd[1] if cmd[0] in (sys.executable, 'sh') else cmd[0]).name,
                                         (result.stderr or result.stdout).strip()[-2000:]))
    return result


def build_and_sign(ui_source, version, revision, build_url, key, pub, notes, work):
    release = ui_source / 'release'
    for name in ('build.py', 'channel.py', 'sign.sh'):
        if not (release / name).is_file():
            raise Refused('%s is not a lumenos-ui checkout with developer release tools' % ui_source)
    out = work / 'build'
    run([sys.executable, '-I', str(release / 'build.py'), '--version', version, '--out', str(out)])
    stem = 'lumenos-ui-' + version
    manifest, archive = out / (stem + '.manifest.json'), out / (stem + '.tar.gz')
    channel = work / 'channel.json'
    cmd = [sys.executable, '-I', str(release / 'channel.py'), '--channel', 'dev', '--manifest', str(manifest),
           '--base-url', build_url, '--dev-revision', str(revision), '--out', str(channel)]
    run(cmd + (['--notes', str(notes)] if notes else []))
    run(['sh', str(release / 'sign.sh'), '--dev', str(key), str(channel)])
    verify(channel, pub, work)
    check_pins(channel, manifest, archive, version, revision, build_url)
    return manifest, archive, channel


def verify(channel, pub, work):
    signers = work / 'allowed_signers'
    signers.write_text('%s namespaces="%s" %s\n' % (DEV_PRINCIPAL, DEV_NAMESPACE, pub))
    with channel.open('rb') as body:
        result = subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', str(signers), '-I', DEV_PRINCIPAL,
                                 '-n', DEV_NAMESPACE, '-s', str(channel) + '.sig'],
                                stdin=body, capture_output=True, timeout=30)
    if result.returncode != 0:
        raise Refused('the signature does not verify as a developer channel')


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_pins(channel, manifest, archive, version, revision, build_url):
    value = json.loads(channel.read_bytes())
    m = json.loads(manifest.read_bytes())
    expected = {
        'channel': 'dev', 'version': version, 'component': 'ui',
        'development': {'schema': 1, 'revision': revision},
        'manifest': {'url': build_url + manifest.name, 'bytes': manifest.stat().st_size, 'sha256': sha256(manifest)},
        'archive': {'url': build_url + archive.name, 'bytes': archive.stat().st_size, 'sha256': sha256(archive)},
    }
    for key, want in expected.items():
        if value.get(key) != want:
            raise Refused('built channel field %r does not pin the built files' % key)
    if m.get('version') != version or m.get('archive', {}).get('sha256') != sha256(archive):
        raise Refused('built manifest does not pin the built archive')


# ---------------------------------------------------------------- publish

def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_new(path, data):
    """Create a file that must not exist yet, durably."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def same_files(directory, files):
    """True when directory holds exactly these names with these bytes."""
    try:
        names = sorted(p.name for p in directory.iterdir())
    except FileNotFoundError:
        return False
    return names == sorted(files) and all(
        not (directory / n).is_symlink() and (directory / n).read_bytes() == data for n, data in files.items())


def publish_dir(parent, name, files):
    """Publish an immutable directory: identical -> 'kept', absent -> 'published', else refuse."""
    target = parent / name
    if target.exists() or target.is_symlink():
        if same_files(target, files):
            return 'kept'
        raise Refused('%s already exists with different contents; it is never replaced' % target.relative_to(parent.parent.parent))
    parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.staging-', dir=parent))
    try:
        for n, data in files.items():
            write_new(staging / n, data)
        os.chmod(staging, 0o755)
        fsync_dir(staging)
        os.rename(staging, target)                    # fails if target appeared meanwhile
        fsync_dir(parent)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return 'published'


def read_current(ui_dir):
    path = ui_dir / 'current'
    if not path.exists():
        return None
    text = path.read_text()
    if path.is_symlink() or not text.endswith('\n') or not REVISION_RE.fullmatch(text[:-1]):
        raise Refused('ui/current is not a revision number; fix it by hand before publishing')
    return int(text[:-1])


def point_current(ui_dir, revision):
    """The one atomic step that changes what the Mirror sees."""
    fd, tmp = tempfile.mkstemp(prefix='.current-', dir=ui_dir)
    try:
        with os.fdopen(fd, 'w') as f:
            f.write('%d\n' % revision)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, ui_dir / 'current')
        fsync_dir(ui_dir)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def publish(dest, version, revision, manifest, archive, channel):
    ui = dest / 'ui'
    ui.mkdir(mode=0o755, exist_ok=True)
    current = read_current(ui)
    channel_bytes = channel.read_bytes()
    if current is not None and revision < current:
        raise Refused('revision %d is lower than the published revision %d' % (revision, current))
    if current == revision:
        published = ui / 'revisions' / str(revision) / 'channel.json'
        if published.is_file() and published.read_bytes() == channel_bytes:
            return {'build': 'kept', 'revision': 'kept', 'current': 'unchanged'}
        raise Refused('revision %d is already published with different metadata; use %d' % (revision, revision + 1))
    build = publish_dir(ui / 'builds', version, {manifest.name: manifest.read_bytes(), archive.name: archive.read_bytes()})
    rev_dir = ui / 'revisions' / str(revision)
    if rev_dir.exists() and (rev_dir / 'channel.json').is_file() and (rev_dir / 'channel.json').read_bytes() == channel_bytes:
        rev = 'kept'                                  # an earlier run stopped before pointing current here
    else:
        rev = publish_dir(ui / 'revisions', str(revision), {
            'channel.json': channel_bytes, 'channel.json.sig': Path(str(channel) + '.sig').read_bytes()})
    point_current(ui, revision)
    return {'build': build, 'revision': rev, 'current': 'moved to %d' % revision}


def inventory(dest, version, revision):
    rows = []
    for rel in ('ui/current', 'ui/revisions/%d/channel.json' % revision, 'ui/revisions/%d/channel.json.sig' % revision,
                'ui/builds/%s/lumenos-ui-%s.manifest.json' % (version, version),
                'ui/builds/%s/lumenos-ui-%s.tar.gz' % (version, version)):
        p = dest / rel
        rows.append((rel, p.stat().st_size, sha256(p)))
    return rows


# ---------------------------------------------------------------- main

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='component', required=True)
    ui = sub.add_parser('ui', help='a lumenos-ui developer build')
    ui.add_argument('--ui-source', required=True, type=Path, help='lumenos-ui checkout to build')
    ui.add_argument('--version', required=True, help='X.Y.Z-dev.YYYYMMDD.N')
    ui.add_argument('--revision', required=True, type=int, help='signed metadata revision, higher each publish')
    ui.add_argument('--server', required=True, help='https://HOST[:PORT]/ the Mirror reaches the server at')
    ui.add_argument('--dest', required=True, type=Path, help='served directory (serve-dev-channel.py --root)')
    ui.add_argument('--key', required=True, type=Path, help='developer ed25519 private key (never the release key)')
    ui.add_argument('--notes', type=Path, help='optional {"title","items"} changelog JSON')
    ui.add_argument('--init', action='store_true', help='create the served directory if it is new or empty')
    ui.add_argument('--stable-signers', type=Path, action='append',
                    help='allowed_signers files listing official keys to refuse (default: this repo)')
    args = parser.parse_args(argv)
    try:
        version = check_version(args.version)
        revision = check_revision(args.revision)
        server = check_server(args.server)
        dest, key, source = args.dest.absolute(), args.key.absolute(), args.ui_source.absolute()
        check_layout(dest, key, source)
        pub = public_key(key)
        check_not_release_key(pub, args.stable_signers or STABLE_SIGNERS)
        open_destination(dest, args.init)
        build_url = server + 'ui/builds/%s/' % version
        with tempfile.TemporaryDirectory(prefix='lumenos-dev-release-') as work:
            built = build_and_sign(source, version, revision, build_url, key, pub, args.notes, Path(work))
            outcome = publish(dest, version, revision, *built)
        rows = inventory(dest, version, revision)
    except Refused as exc:
        print('dev-release: refused: %s' % exc, file=sys.stderr)
        return 2
    fingerprint = subprocess.run(['ssh-keygen', '-l', '-f', '-'], input=pub + '\n',
                                 capture_output=True, text=True).stdout.split()[1:2]
    print('Published %s as revision %d (build %s, revision %s, current %s).' % (
        version, revision, outcome['build'], outcome['revision'], outcome['current']))
    print('Channel address for the Mirror: %sui/channel.json' % server)
    print('Developer signing key: %s' % (fingerprint[0] if fingerprint else pub))
    print('Files under %s:' % dest)
    for rel, size, digest in rows:
        print('  %s  %10d  %s' % (digest, size, rel))
    return 0


if __name__ == '__main__':
    sys.exit(main())
