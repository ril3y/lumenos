#!/usr/bin/env python3
"""Prepare a Mirror's userdata partition for LumenOS layout ab-1 (the reference install step).

This is the per-unit half of an A/B install. The immutable half is one slot built by
image/ab/build-slot.py (Image, imx8mm-mirror.dtb, initrd, root.img, slot.json): the same
bytes on every Mirror. This tool takes that slot plus this unit's facts and writes:

  1. an ext4 on the partition, 1 MiB smaller than it, with a fresh (or given) UUID, holding
     /slots/a/<the five slot files> and the per-unit files under /data/<dir>/upper/...;
  2. zeroes over the reserved last MiB, then the boot control block (active=a), exactly as
     `lumenos-abctl --device PART init --active a`;
  3. a boot.scr for this unit (its userdata start LBA, size, partition number and the new
     UUID) for the installer to put on the FAT boot partition the approved environment loads.

Then it reads everything back: e2fsck, the superblock (UUID, and that the filesystem stops
short of the reserve), every slot file and per-unit file by hash, and the control block. It
writes a JSON receipt. Nothing about a particular Mirror is built in: the partition size
comes from the device itself, and its start LBA and number from the caller's parsed GPT.

    image/ab/prepare-userdata.py --partition /dev/sdX9 --userdata-lba LBA --userdata-part 9 \\
        --slot SLOTDIR [--unit-file SRC=/usr/lib/firmware/brcm/x.txt[:0644] ...] \\
        [--uuid UUID] --boot-scr OUT --receipt OUT.json

It writes only to --partition, --boot-scr and --receipt. It never touches the GPT, another
partition, the environment or the boot areas. Run as root for a real device; as a normal
user (for image files) it builds the filesystem under fakeroot so every file is owned by root.
"""
import argparse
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

ROOT = Path(__file__).resolve().parents[2]
_loader = importlib.machinery.SourceFileLoader('abctl', str(ROOT / 'services/lumenos-ab/lumenos-abctl'))
A = importlib.util.module_from_spec(importlib.util.spec_from_loader('abctl', _loader))
_loader.exec_module(A)
_spec = importlib.util.spec_from_file_location('mkboot', ROOT / 'image/ab/make-boot-script.py')
B = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(B)

LAYOUT = 'ab-1'
SLOT_FILES = ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')
# Directories the initramfs overlays from /data/<dir>/ (image/ab/initramfs/init.c PERSIST).
PERSIST = ('etc', 'home', 'root', 'opt/lumenos', 'usr/lib/firmware', 'var/log', 'var/lib/lumenos',
           'var/lib/NetworkManager', 'var/lib/bluetooth', 'var/lib/systemd')
BLOCK = 4096
UPDATE_MARGIN = 256 << 20
MKFS = os.environ.get('LUMENOS_MKFS', '/usr/sbin/mkfs.ext4')
E2FSCK = os.environ.get('LUMENOS_E2FSCK', '/usr/sbin/e2fsck')
DEBUGFS = os.environ.get('LUMENOS_DEBUGFS', '/usr/sbin/debugfs')


class PrepareError(Exception):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def check_init_matches_persist():
    """The persisted-directory list must be the initramfs's, or files land where nothing reads them."""
    text = (ROOT / 'image/ab/initramfs/init.c').read_text()
    body = text[text.index('PERSIST[] = {'):]
    body = body[:body.index('};')]
    if tuple(re.findall(r'"([^"]+)"', body)) != PERSIST:
        raise PrepareError('PERSIST differs from image/ab/initramfs/init.c')


def load_slot(slot_dir):
    """slot.json must list exactly the four slot files, and each must match its size and hash."""
    slot_dir = Path(slot_dir)
    manifest = json.loads((slot_dir / 'slot.json').read_text())
    if manifest.get('layout') != LAYOUT:
        raise PrepareError('slot.json layout is %r, need %r' % (manifest.get('layout'), LAYOUT))
    files = manifest.get('files')
    if not isinstance(files, dict) or sorted(files) != sorted(SLOT_FILES):
        raise PrepareError('slot.json must list exactly %s' % ', '.join(SLOT_FILES))
    for name in SLOT_FILES:
        entry, path = files[name], slot_dir / name
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size != entry['bytes'] or sha256_file(path) != entry['sha256']:
            raise PrepareError('slot file %s does not match slot.json' % name)
    return manifest


def parse_unit_file(spec):
    """SRC=/abs/dest[:mode] -> (src, data path under /data, dest, mode). Only persisted dirs."""
    src, sep, rest = spec.partition('=')
    if not sep or not src:
        raise PrepareError('--unit-file wants SRC=/path/in/the/os[:mode]: %r' % spec)
    dest, _, mode = rest.partition(':')
    mode = int(mode, 8) if mode else 0o644
    if mode & ~0o7777 or mode & 0o6000:
        raise PrepareError('unit file mode %o not allowed' % mode)
    path = PurePosixPath(dest)
    if not path.is_absolute() or '..' in path.parts or str(path) != dest or dest.endswith('/'):
        raise PrepareError('unit file destination must be a normalised absolute path: %r' % dest)
    rel = PurePosixPath(*path.parts[1:])
    owner = max((d for d in PERSIST if rel == PurePosixPath(d) or PurePosixPath(d) in rel.parents),
                key=len, default=None)
    if owner is None or rel == PurePosixPath(owner):
        raise PrepareError('%s is not inside a persisted directory (%s)' % (dest, ', '.join(PERSIST)))
    st = os.lstat(src)
    if not stat.S_ISREG(st.st_mode):
        raise PrepareError('unit file source %s is not a regular file' % src)
    inner = rel.relative_to(owner)
    return src, PurePosixPath('data', owner, 'upper', inner), dest, mode


def stage(tree, slot_dir, unit_files):
    for name in (*SLOT_FILES, 'slot.json'):
        dst = tree / 'slots/a' / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path(slot_dir) / name, dst)
        dst.chmod(0o644)
    for d in PERSIST:
        for sub in ('upper', 'work'):
            (tree / 'data' / d / sub).mkdir(parents=True, exist_ok=True)
    seen = set()
    for src, data_path, dest, mode in unit_files:
        if data_path in seen:
            raise PrepareError('unit file %s given twice' % dest)
        seen.add(data_path)
        dst = tree / data_path
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        dst.chmod(mode)
    for p in [tree, *tree.rglob('*')]:
        if p.is_dir():
            p.chmod(0o755)


def make_filesystem(tree, partition, fs_bytes, fs_uuid):
    """mkfs.ext4 -d over exactly fs_bytes, every staged file owned 0:0."""
    mkfs = [MKFS, '-q', '-F', '-b', str(BLOCK), '-L', 'LUMENOS', '-U', fs_uuid, '-d', str(tree),
            str(partition), str(fs_bytes // BLOCK)]
    if os.geteuid() == 0:
        subprocess.run(['chown', '-R', '0:0', str(tree)], check=True)
        subprocess.run(mkfs, check=True)
    else:
        if not shutil.which('fakeroot'):
            raise PrepareError('not root and no fakeroot: files would keep the caller\'s uid')
        subprocess.run(['fakeroot', 'sh', '-ec', 'chown -R 0:0 "$1"; shift; exec "$@"', 'sh', str(tree), *mkfs],
                       check=True)


def debugfs(partition, request):
    return subprocess.run([DEBUGFS, '-R', request, str(partition)], capture_output=True, check=True).stdout


def read_back(partition, size, fs_uuid, manifest, unit_files):
    subprocess.run([E2FSCK, '-fn', str(partition)], check=True, capture_output=True)
    with open(partition, 'rb') as f:
        f.seek(1024)
        sb = f.read(1024)
    fake = type('S', (), {'st_mode': stat.S_IFBLK, 'st_rdev': 1})()
    A.check_binding(fake, sb, size, 1, uuidlib.UUID(fs_uuid))      # UUID, magic, clear of the reserve
    checked = {}
    with tempfile.TemporaryDirectory() as tmp:
        wanted = [('/slots/a/' + n, manifest['files'][n]['sha256'], None) for n in SLOT_FILES]
        wanted += [('/' + str(p), sha256_file(src), mode) for src, p, _, mode in unit_files]
        for path, digest, mode in wanted:
            out = Path(tmp) / 'f'
            debugfs(partition, 'dump %s %s' % (shlex.quote(path), shlex.quote(str(out))))
            if not out.exists() or sha256_file(out) != digest:
                raise PrepareError('read-back of %s does not match' % path)
            meta = debugfs(partition, 'stat %s' % shlex.quote(path)).decode()
            m = re.search(r'User:\s+(\d+)\s+Group:\s+(\d+)', meta)
            if not m or m.groups() != ('0', '0'):
                raise PrepareError('%s is not owned by root' % path)
            if mode is not None and not re.search(r'Mode:\s+0?%o\b' % mode, meta):
                raise PrepareError('%s mode is not %o' % (path, mode))
            out.unlink()
            checked[path] = digest
    with A.Transaction(str(partition), writable=False) as tx:
        _, block = A.choose(tx.read())
    if A.describe(block) != {'active': 'a', 'trial': None, 'tries_left': 0, 'seq': 1}:
        raise PrepareError('control block read-back is %r' % A.describe(block))
    return checked


def prepare(partition, lba, part, slot_dir, unit_specs, fs_uuid, boot_scr, receipt, iface='mmc', dev='2'):
    check_init_matches_persist()
    manifest = load_slot(slot_dir)
    unit_files = [parse_unit_file(s) for s in unit_specs]
    fs_uuid = str(uuidlib.UUID(fs_uuid)) if fs_uuid else str(uuidlib.uuid4())
    if lba <= 0 or part <= 0:
        raise PrepareError('--userdata-lba and --userdata-part come from this unit\'s GPT')
    fd = os.open(partition, os.O_RDWR | os.O_CLOEXEC)
    try:
        size = os.lseek(fd, 0, os.SEEK_END)
    finally:
        os.close(fd)
    A.copy_offsets(size)                                  # >= 4 MiB, sector aligned
    fs_bytes = (size - A.CONTROL_RESERVE) // BLOCK * BLOCK
    payload = sum(os.path.getsize(Path(slot_dir) / n) for n in SLOT_FILES)
    # Room for slot b beside slot a, plus the updater's own margin (lumenos-os-update).
    if 2 * payload + UPDATE_MARGIN > fs_bytes:
        raise PrepareError('partition too small: %d bytes cannot hold two %d-byte slots' % (size, payload))
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / 'tree'
        tree.mkdir()
        stage(tree, slot_dir, unit_files)
        make_filesystem(tree, partition, fs_bytes, fs_uuid)
    fd = os.open(partition, os.O_RDWR | os.O_CLOEXEC)
    try:
        if os.lseek(fd, 0, os.SEEK_END) != size:
            raise PrepareError('mkfs changed the partition size')
        os.pwrite(fd, bytes(A.CONTROL_RESERVE), size - A.CONTROL_RESERVE)
        os.fsync(fd)
    finally:
        os.close(fd)
    if A.main(['--device', str(partition), 'init', '--active', 'a']) != 0:
        raise PrepareError('control block init failed')
    checked = read_back(partition, size, fs_uuid, manifest, unit_files)
    text = B.script(B.control_lbas(lba, size // 512), fs_uuid, iface=iface, dev=dev, part=str(part))
    Path(boot_scr).write_bytes(B.legacy_image(text, epoch=0))
    result = {
        'schema': 1, 'layout': LAYOUT, 'partition_bytes': size, 'filesystem_bytes': fs_bytes,
        'filesystem_uuid': fs_uuid, 'userdata_lba': lba, 'userdata_part': part,
        'control': {'copy_offsets': list(A.copy_offsets(size)), 'active': 'a', 'seq': 1},
        'slot': {'a': {n: manifest['files'][n] for n in SLOT_FILES},
                 'slot_json_sha256': sha256_file(Path(slot_dir) / 'slot.json')},
        'unit_files': {dest: checked['/' + str(p)] for _, p, dest, _ in unit_files},
        'boot_scr_sha256': sha256_file(boot_scr),
        'read_back': 'e2fsck, superblock, every file hash and owner, control block',
    }
    Path(receipt).write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--partition', required=True, help='the userdata partition (block device or image file)')
    ap.add_argument('--userdata-lba', type=int, required=True, help='its start LBA, from this unit\'s GPT')
    ap.add_argument('--userdata-part', type=int, required=True, help='its partition number, from the GPT')
    ap.add_argument('--slot', required=True, help='a build-slot.py output directory')
    ap.add_argument('--unit-file', action='append', default=[], metavar='SRC=/PATH[:MODE]')
    ap.add_argument('--uuid', help='filesystem UUID (default: a fresh random one)')
    ap.add_argument('--boot-scr', required=True)
    ap.add_argument('--receipt', required=True)
    ap.add_argument('--iface', default='mmc', help=argparse.SUPPRESS)    # tests: U-Boot sandbox "host"
    ap.add_argument('--dev', default='2', help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    try:
        result = prepare(a.partition, a.userdata_lba, a.userdata_part, a.slot, a.unit_file, a.uuid,
                         a.boot_scr, a.receipt, a.iface, a.dev)
    except (PrepareError, A.ControlError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
        print(json.dumps({'error': str(e)}), file=sys.stderr)
        return 1
    print(json.dumps({'filesystem_uuid': result['filesystem_uuid'], 'receipt': a.receipt}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
