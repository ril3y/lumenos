#!/usr/bin/env python3
"""Build a Mirror's userdata volume image for LumenOS layout ab-1, offline (no device access).

This is the per-unit half of an A/B install. The immutable half is one slot built by
image/ab/build-slot.py (Image, imx8mm-mirror.dtb, initrd, root.img, slot.json): the same
bytes on every Mirror. From that slot and this unit's facts the tool makes, in a NEW private
output directory:

  userdata.img  sparse, exactly --partition-bytes long: an ext4 1 MiB smaller than the
                partition with a fresh (or given) UUID, holding /slots/a/<five slot files>
                and the per-unit files under /data/<dir>/upper/..., then the reserved last
                MiB: zeros and the boot control block (active=a), as `lumenos-abctl init`.
  boot.scr      for this unit: its userdata start LBA, size, partition number and the UUID.
  receipt.json  written last, after every check: sizes, UUID, control offsets, the frozen
                input hashes, and `write_extents`.

It never opens a device. lemonshatter's native writer, which holds the target, enforces the
approved plan, cancels per I/O and reads back, writes the image: every `write_extents` range
(offset and length within the partition, with its sha256) and nothing else. Those ranges are
every block the ext4 marks used (superblocks, group tables, bitmaps, inode tables, journal,
directories, files) plus the whole reserved tail. The other blocks are free space and are
never read, so the writer need not erase the partition first (tested: the extents applied
over random bytes pass e2fsck and every file reads back).

Inputs are frozen first: each slot file and per-unit file is opened without following links,
must be a regular file, and is copied into the private staging tree while it is hashed; the
copies are what gets checked against slot.json, built and read back. The boot script and
every argument are validated before anything is built. Any failure removes the output
directory, so no partial result is left to use.

    image/ab/prepare-userdata.py --partition-bytes N --userdata-lba LBA --userdata-part 9 \\
        --slot SLOTDIR [--unit-file SRC=/usr/lib/firmware/brcm/x.txt[:0644] ...] \\
        [--uuid UUID] --out NEWDIR

--partition-bytes, --userdata-lba and --userdata-part come from this unit's parsed GPT;
nothing about a particular Mirror is built in. As a normal user it builds under fakeroot so
every file in the image is owned by root.
"""
import argparse
import errno
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid as uuidlib
from pathlib import Path, PurePosixPath

# Where the fixed sibling files come from.
#
# Installer mode: LUMENOS_AB_TOOL_ROOT_FD names an inherited, held directory descriptor for the
# authenticated closure root. It must be strict decimal 3..1023, with no sign, whitespace or leading
# zero, an open, readable (not O_PATH) directory. Every sibling is then read through a private
# duplicate of that descriptor by fixed relative names, walked component by component with
# O_NOFOLLOW. The two Python siblings are compiled from those bounded bytes (no bytecode cache),
# init.c is read the same way, and mkfs receives the pinned profile as an inherited descriptor of the
# held mke2fs.conf. Nothing is resolved through the tree's pathname, and a present but unusable value
# refuses before anything is loaded: there is no fallback.
#
# Legacy mode, when the variable is absent: siblings come from this file's resolved path. This is for
# standalone and test use only, not the installer path.
TOOL_ROOT_FD_ENV = 'LUMENOS_AB_TOOL_ROOT_FD'
SIBLING_MAX = 1 << 20
ROOT_FD = None


def _refuse_early(message):
    print(json.dumps({'error': message}), file=sys.stderr)
    raise SystemExit(2)


def _held_root(raw):
    """Validate the inherited root descriptor; return a private (close-on-exec) duplicate."""
    if not re.fullmatch(r'[1-9][0-9]{0,3}', raw) or not 3 <= int(raw) <= 1023:
        _refuse_early('%s must be a decimal descriptor 3..1023' % TOOL_ROOT_FD_ENV)
    fd = int(raw)
    try:
        flags = fcntl.fcntl(fd, fcntl.F_GETFL)
        info = os.fstat(fd)
    except OSError:
        _refuse_early('%s is not an open descriptor' % TOOL_ROOT_FD_ENV)
    if not stat.S_ISDIR(info.st_mode) or flags & getattr(os, 'O_PATH', 0) or flags & os.O_ACCMODE != os.O_RDONLY:
        _refuse_early('%s must be a readable directory descriptor' % TOOL_ROOT_FD_ENV)
    own = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 3)
    try:
        os.listdir(own)                                  # readable as a directory, not just open
    except OSError:
        os.close(own)
        _refuse_early('%s must be a readable directory descriptor' % TOOL_ROOT_FD_ENV)
    return own


def open_sibling(rel):
    """Open a fixed closure-relative regular file under the held root, no link at any component."""
    parts = rel.split('/')
    cur = ROOT_FD
    opened = []
    try:
        for part in parts[:-1]:
            cur = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=cur)
            opened.append(cur)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=cur)
    finally:
        for d in opened:
            os.close(d)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise PrepareError('%s in the tool closure is not a regular file' % rel)
    return fd


def read_sibling(rel):
    fd = open_sibling(rel)
    try:
        data = b''
        while len(data) <= SIBLING_MAX:
            chunk = os.read(fd, SIBLING_MAX + 1 - len(data))
            if not chunk:
                break
            data += chunk
    finally:
        os.close(fd)
    if len(data) > SIBLING_MAX:
        raise PrepareError('%s in the tool closure is too large' % rel)
    return data


def _load_sibling(name, rel):
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader=None))
    module.__file__ = '<tool-root>/' + rel
    exec(compile(read_sibling(rel), module.__file__, 'exec', dont_inherit=True), module.__dict__)
    return module


class PrepareError(Exception):
    pass


if TOOL_ROOT_FD_ENV in os.environ:
    ROOT_FD = _held_root(os.environ[TOOL_ROOT_FD_ENV])
    ROOT = None
    try:
        A = _load_sibling('abctl', 'services/lumenos-ab/lumenos-abctl')
        B = _load_sibling('mkboot', 'image/ab/make-boot-script.py')
    except (OSError, PrepareError) as e:
        _refuse_early('tool closure sibling unavailable: %s' % e)
else:                                                       # legacy (standalone/test) path mode
    ROOT = Path(__file__).resolve().parents[2]
    _loader = importlib.machinery.SourceFileLoader('abctl', str(ROOT / 'services/lumenos-ab/lumenos-abctl'))
    A = importlib.util.module_from_spec(importlib.util.spec_from_loader('abctl', _loader))
    _loader.exec_module(A)
    _spec = importlib.util.spec_from_file_location('mkboot', ROOT / 'image/ab/make-boot-script.py')
    B = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(B)

LAYOUT = 'ab-1'
TOOL = 'image/ab/prepare-userdata.py'
SCHEMA = 1
SLOT_FILES = ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')
FILE_MODE = 0o644
# Directories the initramfs overlays from /data/<dir>/ (image/ab/initramfs/init.c PERSIST).
PERSIST = ('etc', 'home', 'root', 'opt/lumenos', 'usr/lib/firmware', 'var/log', 'var/lib/lumenos',
           'var/lib/NetworkManager', 'var/lib/bluetooth', 'var/lib/systemd',
           'var/lib/lumenos-control', 'var/lib/lumenos-control-bootstrap', 'var/lib/lumenos-control-tls',
           'var/lib/lumenos-control-updates', 'var/lib/lumenos-service-control', 'var/lib/lumenos-update',
           'var/lib/lumenos-wakeword', 'var/lib/lumenos-kiosk', 'var/lib/mirror-firstboot')
BLOCK = 4096
UPDATE_MARGIN = 256 << 20           # lumenos-os-update's free-space margin for staging slot b
MAX_LBA = (1 << 32) - 1             # the stock U-Boot's mmc read/write take 32-bit block numbers
MKFS = os.environ.get('LUMENOS_MKFS', '/usr/sbin/mkfs.ext4')
E2FSCK = os.environ.get('LUMENOS_E2FSCK', '/usr/sbin/e2fsck')
DEBUGFS = os.environ.get('LUMENOS_DEBUGFS', '/usr/sbin/debugfs')
DUMPE2FS = os.environ.get('LUMENOS_DUMPE2FS', '/usr/sbin/dumpe2fs')
# The pinned creation profile and the exact superblock feature set it must produce (U-Boot 2020.04 verified).
MKE2FS_CONF_REL = 'image/ab/mke2fs.conf'
MKE2FS_CONF = None if ROOT is None else ROOT / MKE2FS_CONF_REL
EXT4_FEATURES = frozenset(('has_journal', 'ext_attr', 'resize_inode', 'dir_index', 'orphan_file', 'filetype',
                           'extent', '64bit', 'flex_bg', 'metadata_csum_seed', 'sparse_super', 'large_file',
                           'huge_file', 'dir_nlink', 'extra_isize', 'metadata_csum'))
INODE_SIZE = 256


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def check_init_matches_persist():
    """The persisted-directory list must be the initramfs's, or files land where nothing reads them."""
    rel = 'image/ab/initramfs/init.c'
    text = read_sibling(rel).decode() if ROOT is None else (ROOT / rel).read_text()
    body = text[text.index('PERSIST[] = {'):]
    body = body[:body.index('};')]
    if tuple(re.findall(r'"([^"]+)"', body)) != PERSIST:
        raise PrepareError('PERSIST differs from image/ab/initramfs/init.c')


def write_all(fd, data):
    """os.write until every byte is written; a zero-byte write is an error, never success."""
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        if n <= 0:
            raise PrepareError('write made no progress')
        view = view[n:]


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def freeze(src, dst, mode):
    """Copy src (no links, regular file) to a new dst while hashing; return (sha256, bytes)."""
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        raise PrepareError('%s does not exist' % src)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise PrepareError('%s is a symbolic link' % src)
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PrepareError('%s is not a regular file' % src)
        dst.parent.mkdir(parents=True, exist_ok=True)
        out = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        h, n = hashlib.sha256(), 0
        try:
            while True:
                chunk = os.read(fd, 1 << 20)
                if not chunk:
                    break
                h.update(chunk)
                n += len(chunk)
                write_all(out, chunk)
            os.fchmod(out, mode)
            os.fsync(out)
        finally:
            os.close(out)
    finally:
        os.close(fd)
    return h.hexdigest(), n


def parse_unit_file(spec):
    """SRC=/abs/dest[:mode] -> (src, path in the image, dest, mode). Only persisted dirs."""
    src, sep, rest = spec.partition('=')
    if not sep or not src:
        raise PrepareError('--unit-file wants SRC=/path/in/the/os[:mode]: %r' % spec)
    dest, _, mode = rest.partition(':')
    mode = int(mode, 8) if mode else FILE_MODE
    if mode & ~0o777:
        raise PrepareError('unit file mode %o not allowed (no setuid, setgid or sticky)' % mode)
    path = PurePosixPath(dest)
    if not path.is_absolute() or '..' in path.parts or str(path) != dest or dest.endswith('/'):
        raise PrepareError('unit file destination must be a normalised absolute path: %r' % dest)
    rel = PurePosixPath(*path.parts[1:])
    owner = max((d for d in PERSIST if PurePosixPath(d) in rel.parents), key=len, default=None)
    if owner is None:
        raise PrepareError('%s is not inside a persisted directory (%s)' % (dest, ', '.join(PERSIST)))
    return src, PurePosixPath('data', owner, 'upper', rel.relative_to(owner)), dest, mode


def freeze_inputs(tree, slot_dir, unit_specs):
    """Freeze the slot and the per-unit files into the staging tree; check the copies."""
    slot_dir = Path(slot_dir)
    expect = {}
    sha, n = freeze(slot_dir / 'slot.json', tree / 'slots/a/slot.json', FILE_MODE)
    expect['/slots/a/slot.json'] = (sha, n, FILE_MODE)
    manifest = json.loads((tree / 'slots/a/slot.json').read_text())
    if manifest.get('layout') != LAYOUT:
        raise PrepareError('slot.json layout is %r, need %r' % (manifest.get('layout'), LAYOUT))
    files = manifest.get('files')
    if not isinstance(files, dict) or sorted(files) != sorted(SLOT_FILES):
        raise PrepareError('slot.json must list exactly %s' % ', '.join(SLOT_FILES))
    for name in SLOT_FILES:
        sha, n = freeze(slot_dir / name, tree / 'slots/a' / name, FILE_MODE)
        if (sha, n) != (files[name].get('sha256'), files[name].get('bytes')):
            raise PrepareError('slot file %s does not match slot.json' % name)
        expect['/slots/a/' + name] = (sha, n, FILE_MODE)
    units = {}
    for spec in unit_specs:
        src, data_path, dest, mode = parse_unit_file(spec)
        if '/' + str(data_path) in expect:
            raise PrepareError('unit file %s given twice' % dest)
        sha, n = freeze(src, tree / data_path, mode)
        expect['/' + str(data_path)] = (sha, n, mode)
        units[dest] = sha
    for d in PERSIST:
        for sub in ('upper', 'work'):
            (tree / 'data' / d / sub).mkdir(parents=True, exist_ok=True)
    for p in [tree, *tree.rglob('*')]:
        if p.is_dir():
            p.chmod(0o755)
    return manifest, expect, units


def make_filesystem(tree, image, fs_bytes, fs_uuid):
    """mkfs.ext4 -d over exactly fs_bytes of the image, every staged file owned 0:0."""
    mkfs = [MKFS, '-q', '-F', '-b', str(BLOCK), '-I', str(INODE_SIZE), '-L', 'LUMENOS', '-U', fs_uuid,
            '-d', str(tree), str(image), str(fs_bytes // BLOCK)]
    conf_fd = None
    pass_fds = ()
    if ROOT is None:
        # The held profile itself goes to mkfs as an inherited descriptor (same number through
        # fakeroot, sh and exec), so mkfs reads that inode and no tree pathname.
        try:
            conf_fd = open_sibling(MKE2FS_CONF_REL)
        except OSError:
            raise PrepareError('pinned image/ab/mke2fs.conf is missing')
        config = '/proc/self/fd/%d' % conf_fd
        pass_fds = (conf_fd,)
    elif not MKE2FS_CONF.is_file():
        raise PrepareError('pinned image/ab/mke2fs.conf is missing')
    else:
        config = str(MKE2FS_CONF)
    env = {**os.environ, 'MKE2FS_CONFIG': config, 'LC_ALL': 'C'}
    env.pop(TOOL_ROOT_FD_ENV, None)                   # meaningless (and closed) in the children
    try:
        if os.geteuid() == 0:
            subprocess.run(['chown', '-R', '0:0', str(tree)], check=True)
            subprocess.run(mkfs, check=True, capture_output=True, env=env, pass_fds=pass_fds)
        else:
            if not shutil.which('fakeroot'):
                raise PrepareError('not root and no fakeroot: files would keep the caller\'s uid')
            subprocess.run(['fakeroot', 'sh', '-ec', 'chown -R 0:0 "$1"; shift; exec "$@"', 'sh', str(tree), *mkfs],
                           check=True, capture_output=True, env=env, pass_fds=pass_fds)
    finally:
        if conf_fd is not None:
            os.close(conf_fd)
    check_features(image)


def check_features(image):
    """The created superblock must carry exactly the pinned, U-Boot-verified features and inode size."""
    out = subprocess.run([DUMPE2FS, '-h', str(image)], capture_output=True, text=True, check=True,
                         env={**os.environ, 'LC_ALL': 'C'}).stdout
    fields = dict(line.split(':', 1) for line in out.splitlines() if ':' in line)
    features = frozenset(fields.get('Filesystem features', '').split())
    if features != EXT4_FEATURES:
        raise PrepareError('ext4 features %s differ from the pinned U-Boot-verified set (extra %s, missing %s)'
                           % (sorted(features), sorted(features - EXT4_FEATURES), sorted(EXT4_FEATURES - features)))
    if fields.get('Inode size', '').strip() != str(INODE_SIZE):
        raise PrepareError('ext4 inode size differs from %d' % INODE_SIZE)


def used_extents(image, fs_bytes):
    """Byte ranges of every block the ext4 marks used, from its block bitmaps."""
    out = subprocess.run([DUMPE2FS, str(image)], capture_output=True, text=True, check=True).stdout
    total = fs_bytes // BLOCK
    groups = re.findall(r'^Group \d+: \(Blocks (\d+)-(\d+)\)[^\n]*\n(?:  (?!Free blocks)[^\n]*\n)*'
                        r'  Free blocks: ([^\n]*)', out, re.M)
    if not groups or int(groups[-1][1]) != total - 1:
        raise PrepareError('could not read every block group from dumpe2fs')
    free = []
    for _, _, ranges in groups:
        for part in filter(None, (s.strip() for s in ranges.split(','))):
            lo, _, hi = part.partition('-')
            free.append((int(lo), int(hi or lo) + 1))
    used, at = [], 0
    for lo, hi in sorted(free):
        if lo > at:
            used.append((at, lo))
        at = max(at, hi)
    if at < total:
        used.append((at, total))
    return [(lo * BLOCK, (hi - lo) * BLOCK) for lo, hi in used]


def debugfs(image, request):
    return subprocess.run([DEBUGFS, '-R', request, str(image)], capture_output=True, check=True).stdout


def inode_fields(meta):
    mode = re.search(r'Mode:\s+0?([0-7]+)', meta)
    owner = re.search(r'User:\s+(\d+)\s+Group:\s+(\d+)', meta)
    if not mode or not owner:
        raise PrepareError('cannot read inode metadata')
    return int(mode.group(1), 8), owner.group(1), owner.group(2)


def read_back(image, size, fs_uuid, expect):
    subprocess.run([E2FSCK, '-fn', str(image)], check=True, capture_output=True)
    with open(image, 'rb') as f:
        f.seek(1024)
        sb = f.read(1024)
    fake = type('S', (), {'st_mode': stat.S_IFBLK, 'st_rdev': 1})()
    A.check_binding(fake, sb, size, 1, uuidlib.UUID(fs_uuid))      # UUID, magic, clear of the reserve
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'f'
        for path, (digest, nbytes, mode) in sorted(expect.items()):
            debugfs(image, 'dump %s %s' % (shlex.quote(path), shlex.quote(str(out))))
            if not out.exists() or out.stat().st_size != nbytes or sha256_file(out) != digest:
                raise PrepareError('read-back of %s does not match its frozen input' % path)
            out.unlink()
            if inode_fields(debugfs(image, 'stat %s' % shlex.quote(path)).decode()) != (mode, '0', '0'):
                raise PrepareError('%s is not root-owned with mode %o' % (path, mode))
    with A.Transaction(str(image), writable=False) as tx:
        _, block = A.choose(tx.read())
    if A.describe(block) != {'active': 'a', 'trial': None, 'tries_left': 0, 'seq': 1}:
        raise PrepareError('control block read-back is %r' % A.describe(block))


def write_new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
    try:
        write_all(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def check_extents(extents, size):
    """Sorted, non-empty, block-aligned, non-overlapping and inside the partition."""
    at = 0
    for off, length in extents:
        if off % BLOCK or length <= 0 or length % 512 or off < at or off + length > size:
            raise PrepareError('bad write extent (%d, %d)' % (off, length))
        at = off + length


def extent_rows(image, extents, size):
    check_extents(extents, size)
    rows = []
    with open(image, 'rb') as f:
        if os.fstat(f.fileno()).st_size != size:
            raise PrepareError('image size changed')
        for off, length in extents:
            f.seek(off)
            h, left = hashlib.sha256(), length
            while left:
                chunk = f.read(min(left, 1 << 20))
                if not chunk:
                    raise PrepareError('image ended early at %d' % (off + length - left))
                h.update(chunk)
                left -= len(chunk)
            rows.append({'offset': off, 'bytes': length, 'sha256': h.hexdigest()})
    return rows


def prepare(size, lba, part, slot_dir, unit_specs, fs_uuid, out, iface='mmc', dev='2'):
    # Everything is validated before anything is built.
    check_init_matches_persist()
    A.copy_offsets(size)                                  # >= 4 MiB, sector aligned
    if not (0 < lba and lba + size // 512 - 1 <= MAX_LBA) or not 0 < part < 129:
        raise PrepareError('userdata LBA %d, %d sectors, partition %d: out of range' % (lba, size // 512, part))
    fs_uuid = str(uuidlib.UUID(fs_uuid)) if fs_uuid else str(uuidlib.uuid4())
    script = B.legacy_image(B.script(B.control_lbas(lba, size // 512), fs_uuid, iface=iface, dev=dev,
                                     part=str(part)), epoch=0)
    for spec in unit_specs:
        parse_unit_file(spec)                             # syntax and placement, before any copy
    fs_bytes = (size - A.CONTROL_RESERVE) // BLOCK * BLOCK
    out = Path(out)
    os.mkdir(out, 0o700)                                  # new and private: no output can alias anything
    try:
        staging = out / '.staging'
        tree = staging / 'tree'
        os.mkdir(staging, 0o700)
        os.mkdir(tree, 0o755)
        manifest, expect, units = freeze_inputs(tree, slot_dir, unit_specs)
        payload = sum(manifest['files'][n]['bytes'] for n in SLOT_FILES)
        if 2 * payload + UPDATE_MARGIN > fs_bytes:
            raise PrepareError('partition too small: %d bytes cannot hold two %d-byte slots' % (size, payload))
        image = out / 'userdata.img'
        fd = os.open(image, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            os.ftruncate(fd, size)
        finally:
            os.close(fd)
        make_filesystem(tree, image, fs_bytes, fs_uuid)
        shutil.rmtree(staging)
        if os.path.getsize(image) != size:
            raise PrepareError('mkfs changed the image size')
        if A.main(['--device', str(image), 'init', '--active', 'a']) != 0:
            raise PrepareError('control block init failed')
        read_back(image, size, fs_uuid, expect)
        rows = extent_rows(image, used_extents(image, fs_bytes) + [(size - A.CONTROL_RESERVE, A.CONTROL_RESERVE)],
                           size)
        write_new(out / 'boot.scr', script)
        result = {
            'schema': SCHEMA, 'tool': TOOL, 'layout': LAYOUT,
            'partition_bytes': size, 'filesystem_bytes': fs_bytes, 'filesystem_uuid': fs_uuid,
            'userdata_lba': lba, 'userdata_part': part,
            'control': {'copy_offsets': list(A.copy_offsets(size)), 'active': 'a', 'seq': 1},
            'slot_json_sha256': expect['/slots/a/slot.json'][0],
            'slot': {n: manifest['files'][n] for n in SLOT_FILES},
            'unit_files': units,
            'image': 'userdata.img',
            'write_extents': rows,
            'write_bytes': sum(r['bytes'] for r in rows),
            'boot_scr': {'file': 'boot.scr', 'sha256': hashlib.sha256(script).hexdigest()},
            'read_back': 'e2fsck; superblock UUID and size; every slot and per-unit file: bytes, hash, '
                         'owner 0:0, mode; control block active=a seq 1',
        }
        write_new(out / '.receipt.json', (json.dumps(result, indent=2, sort_keys=True) + '\n').encode())
        os.rename(out / '.receipt.json', out / 'receipt.json')
        fsync_dir(out)                                    # the receipt's name is durable
        fsync_dir(out.resolve().parent)                   # and so is the directory's
        return result
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)            # no partial output is left to use
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--partition-bytes', type=int, required=True, help='userdata size, from this unit\'s GPT')
    ap.add_argument('--userdata-lba', type=int, required=True, help='its start LBA, from the GPT')
    ap.add_argument('--userdata-part', type=int, required=True, help='its partition number, from the GPT')
    ap.add_argument('--slot', required=True, help='a build-slot.py output directory')
    ap.add_argument('--unit-file', action='append', default=[], metavar='SRC=/PATH[:MODE]')
    ap.add_argument('--uuid', help='filesystem UUID (default: a fresh random one)')
    ap.add_argument('--out', required=True, help='a new directory for userdata.img, boot.scr, receipt.json')
    ap.add_argument('--iface', default='mmc', help=argparse.SUPPRESS)    # tests: U-Boot sandbox "host"
    ap.add_argument('--dev', default='2', help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    try:
        result = prepare(a.partition_bytes, a.userdata_lba, a.userdata_part, a.slot, a.unit_file, a.uuid,
                         a.out, a.iface, a.dev)
    except (PrepareError, A.ControlError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
        print(json.dumps({'error': str(e)}), file=sys.stderr)
        return 1
    print(json.dumps({'filesystem_uuid': result['filesystem_uuid'], 'write_bytes': result['write_bytes'],
                      'out': a.out}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
