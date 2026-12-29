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

Every write goes through a directory handle opened without following links and owned by
the publishing user, under an exclusive lock on the served root, so two publishes cannot
interleave and a planted link cannot redirect a write.
"""
import argparse
import contextlib
import datetime
import errno
import fcntl
import ipaddress
import hashlib
import json
import os
import re
import secrets
import stat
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
    # The Mirror's own bounds: at most 64 characters, core parts below 2^31, sequence at most 2^53-1.
    if len(value) > 64 or any(int(n) > (1 << 31) - 1 for n in m.groups()[:3]) or int(m.group(5)) > MAX_REVISION:
        raise Refused('version exceeds the Mirror\'s bounds (64 characters, core < 2^31, sequence <= 2^53-1)')
    return value


def check_revision(value):
    if type(value) is not int or not 1 <= value <= MAX_REVISION:
        raise Refused('revision must be an integer from 1 to %d' % MAX_REVISION)
    return value


HOST_RE = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*')


def check_server(value):
    """https://host[:port]/ in the canonical form the Mirror's developer URL rules accept
    (lower-case host or normalized IP, decimal port, no userinfo, %, query or fragment)."""
    bad = Refused('--server must be canonical https://HOST[:PORT]/ (lower-case host, nothing after the slash)')
    if (type(value) is not str or not 0 < len(value) <= 1024 or not value.isascii() or '%' in value
            or '\\' in value or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)):
        raise bad
    try:
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise bad from None
    if (not value.startswith('https://') or parts.scheme != 'https' or not host or '@' in parts.netloc
            or parts.query or parts.fragment or parts.path != '/' or value.endswith('?') or value.endswith('#')):
        raise bad
    try:
        address = ipaddress.ip_address(host)
        normal = '[%s]' % address.compressed if address.version == 6 else str(address)
    except ValueError:
        if len(host) > 253 or not HOST_RE.fullmatch(host):
            raise bad from None
        normal = host
    if port is not None and not 1 <= port <= 65535 or port == 443:   # the Mirror drops :443; omit it
        raise bad
    if parts.netloc != normal + ('' if port is None else ':%d' % port):
        raise bad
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


class Root:
    """The served root, held open: no-follow, owner-checked directory handles under an
    exclusive lock that lasts from the current-revision check to the pointer switch."""

    def __init__(self, fd):
        self.fd = fd

    def close(self):
        os.close(self.fd)


def _own_dir(fd, what):
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        os.close(fd)
        raise Refused('%s must be a directory owned by you and not writable by others' % what)
    return fd


def open_dir(parent_fd, name, what, create=False):
    """A child directory, never through a link; created 0755 when asked and missing."""
    if create:
        try:
            os.mkdir(name, 0o755, dir_fd=parent_fd)
        except FileExistsError:
            pass
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent_fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise Refused('%s is a link or not a directory; refusing to write through it' % what) from None
        raise
    return _own_dir(fd, what)


def read_file(dir_fd, name, limit=1 << 27):
    """Bytes of a regular file (no link), or None if absent; refuses anything else."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise Refused('%s is a link; refusing it' % name) from None
        raise
    with os.fdopen(fd, 'rb') as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise Refused('%s is not a regular file within bounds' % name)
        return f.read(limit + 1)


def fsync_fd(fd):
    os.fsync(fd)


def write_new(dir_fd, name, data):
    """Create a file that must not exist yet, durably."""
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644, dir_fd=dir_fd)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def open_destination(dest, init):
    """Lock and return the served root: an existing marked root owned by you, or (with
    --init) a new or empty directory. A link, a foreign owner or a foreign tree refuses."""
    if dest.is_symlink():
        raise Refused('the served directory must not be a link: %s' % dest)
    if not dest.exists():
        if not init:
            raise Refused('%s is not a developer channel yet; pass --init to create it' % dest)
        dest.mkdir(mode=0o755, parents=True)
    try:
        fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as exc:
        raise Refused('cannot open the served directory %s: %s' % (dest, exc.strerror)) from None
    _own_dir(fd, 'the served directory')
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise Refused('another publish into %s is running; try again when it finishes' % dest) from None
    try:
        marker = read_file(fd, MARKER, 64)
        if marker is None:
            if os.listdir(fd):
                raise Refused('%s is not a LumenOS developer channel and is not empty; refusing to write there' % dest)
            if not init:
                raise Refused('%s is not a developer channel yet; pass --init to create it' % dest)
            write_new(fd, MARKER, MARKER_BODY)
            fsync_fd(fd)
        elif marker != MARKER_BODY:
            raise Refused('served directory marker is not ours: %s' % (dest / MARKER))
    except BaseException:
        os.close(fd)
        raise
    return Root(fd)


# ---------------------------------------------------------------- build and sign

def run(cmd, **kw):
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600, **kw)
    if result.returncode != 0:
        script = next((c for c in cmd[1:] if c.endswith(('.py', '.sh'))), cmd[0])
        raise Refused('%s failed:\n%s' % (Path(script).name,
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


def verify_bytes(raw, sig, pub, work):
    """True when sig is a developer signature over raw by this key."""
    signers, sig_path = work / 'allowed_signers', work / 'check.sig'
    signers.write_text('%s namespaces="%s" %s\n' % (DEV_PRINCIPAL, DEV_NAMESPACE, pub))
    sig_path.write_bytes(sig)
    result = subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', str(signers), '-I', DEV_PRINCIPAL,
                             '-n', DEV_NAMESPACE, '-s', str(sig_path)], input=raw, capture_output=True, timeout=30)
    return result.returncode == 0


def verify(channel, pub, work):
    if not verify_bytes(channel.read_bytes(), Path(str(channel) + '.sig').read_bytes(), pub, work):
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

def same_files(dir_fd, files):
    """True when the directory holds exactly these names with these bytes (no links)."""
    return sorted(os.listdir(dir_fd)) == sorted(files) and all(
        read_file(dir_fd, n) == data for n, data in files.items())


def publish_dir(parent_fd, name, files, label, may_create=True):
    """Publish an immutable directory: identical -> 'kept', absent -> 'published', else refuse."""
    existing = open_dir(parent_fd, name, label)
    if existing is not None:
        try:
            if same_files(existing, files):
                return 'kept'
        finally:
            os.close(existing)
        raise Refused('%s already exists with different or missing files; it is never replaced' % label)
    if not may_create:
        raise Refused('%s is missing although ui/current names it; repair the served directory by hand' % label)
    staging = '.staging-' + secrets.token_hex(8)
    os.mkdir(staging, 0o700, dir_fd=parent_fd)
    written = []
    try:
        sfd = open_dir(parent_fd, staging, label)
        try:
            for n, data in files.items():
                write_new(sfd, n, data)
                written.append(n)
            os.chmod(sfd, 0o755)
            fsync_fd(sfd)
        finally:
            os.close(sfd)
        appeared = open_dir(parent_fd, name, label)
        if appeared is not None:                               # appeared meanwhile: never replace
            os.close(appeared)
            raise Refused('%s appeared during publication' % label)
        os.rename(staging, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        fsync_fd(parent_fd)
    except BaseException:
        try:
            sfd = os.open(staging, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            for n in written:
                os.unlink(n, dir_fd=sfd)
            os.close(sfd)
            os.rmdir(staging, dir_fd=parent_fd)
        except OSError:
            pass
        raise
    return 'published'


def read_current(ui_fd):
    raw = read_file(ui_fd, 'current', 32)
    if raw is None:
        return None
    text = raw.decode('ascii', 'replace')
    if not text.endswith('\n') or not REVISION_RE.fullmatch(text[:-1]) or int(text[:-1]) > MAX_REVISION:
        raise Refused('ui/current is not a revision number; fix it by hand before publishing')
    return int(text[:-1])


def point_current(ui_fd, revision):
    """The one atomic step that changes what the Mirror sees."""
    tmp = '.current-' + secrets.token_hex(8)
    write_new(ui_fd, tmp, b'%d\n' % revision)
    try:
        os.replace(tmp, 'current', src_dir_fd=ui_fd, dst_dir_fd=ui_fd)
        fsync_fd(ui_fd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=ui_fd)
        except OSError:
            pass
        raise


def check_revision_set(rev_fd, channel_bytes, pub, work, label):
    """An existing revision directory is reused only if it is exactly this channel with a
    signature that verifies under this developer key."""
    if sorted(os.listdir(rev_fd)) != ['channel.json', 'channel.json.sig'] or read_file(rev_fd, 'channel.json') != channel_bytes:
        return False
    sig = read_file(rev_fd, 'channel.json.sig', 8192)
    if not sig or not verify_bytes(channel_bytes, sig, pub, work):
        raise Refused('%s has a signature that does not verify; repair it by hand' % label)
    return True


def publish(root, version, revision, manifest, archive, channel, pub, work):
    """Under the root lock: compare with current, publish build and revision, switch current.
    A no-op or reuse happens only after the whole published set is checked; a no-op
    (revision == current) creates nothing at all."""
    with contextlib.ExitStack() as fds:
        def held(fd):
            if fd is not None:
                fds.callback(os.close, fd)
            return fd

        ui = held(open_dir(root.fd, 'ui', 'ui/'))
        current = read_current(ui) if ui is not None else None
        noop = current == revision
        if ui is None:
            ui = held(open_dir(root.fd, 'ui', 'ui/', create=True))
        channel_bytes = channel.read_bytes()
        sig_bytes = Path(str(channel) + '.sig').read_bytes()
        build_files = {manifest.name: manifest.read_bytes(), archive.name: archive.read_bytes()}
        rev_label, build_label = 'ui/revisions/%d' % revision, 'ui/builds/' + version
        if current is not None and revision < current:
            raise Refused('revision %d is lower than the published revision %d' % (revision, current))
        builds = held(open_dir(ui, 'builds', 'ui/builds', create=not noop))
        revisions = held(open_dir(ui, 'revisions', 'ui/revisions', create=not noop))
        if noop:
            rev_fd = held(open_dir(revisions, str(revision), rev_label)) if revisions is not None else None
            if builds is None or rev_fd is None:
                raise Refused('the files for revision %d are missing although ui/current names it; repair by hand' % revision)
            if not check_revision_set(rev_fd, channel_bytes, pub, work, rev_label):
                raise Refused('revision %d is already published with different metadata; use %d' % (revision, revision + 1))
            build = publish_dir(builds, version, build_files, build_label, may_create=False)
            return {'build': build, 'revision': 'kept', 'current': 'unchanged'}
        build = publish_dir(builds, version, build_files, build_label)
        rev_fd = held(open_dir(revisions, str(revision), rev_label))
        if rev_fd is not None:                         # an earlier run stopped before pointing current here
            if not check_revision_set(rev_fd, channel_bytes, pub, work, rev_label):
                raise Refused('%s already exists with different files; use %d' % (rev_label, revision + 1))
            rev = 'kept'
        else:
            rev = publish_dir(revisions, str(revision), {'channel.json': channel_bytes, 'channel.json.sig': sig_bytes}, rev_label)
        point_current(ui, revision)
        return {'build': build, 'revision': rev, 'current': 'moved to %d' % revision}


def inventory(root, version, revision):
    rows = []
    for rel in ('ui/current', 'ui/revisions/%d/channel.json' % revision, 'ui/revisions/%d/channel.json.sig' % revision,
                'ui/builds/%s/lumenos-ui-%s.manifest.json' % (version, version),
                'ui/builds/%s/lumenos-ui-%s.tar.gz' % (version, version)):
        *dirs, name = rel.split('/')
        fds = [root.fd]
        try:
            for d in dirs:
                fds.append(open_dir(fds[-1], d, d))
            data = read_file(fds[-1], name)
        finally:
            for fd in fds[1:]:
                os.close(fd)
        rows.append((rel, len(data), hashlib.sha256(data).hexdigest()))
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
        build_url = server + 'ui/builds/%s/' % version
        with tempfile.TemporaryDirectory(prefix='lumenos-dev-release-') as work:
            built = build_and_sign(source, version, revision, build_url, key, pub, args.notes, Path(work))
            root = open_destination(dest, args.init)   # lock held from the current check to the switch
            try:
                outcome = publish(root, version, revision, *built, pub, Path(work))
                rows = inventory(root, version, revision)
            finally:
                root.close()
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
