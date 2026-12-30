"""image/ab/prepare-userdata.py: the per-unit half of an ab-1 install, as an offline image.

Always: builds the image from a small fake slot, then plays lemonshatter's native writer by
copying only `write_extents` onto a partition full of random bytes, and checks that result
from outside (e2fsck, the superblock, every file, owner and mode, the control block,
boot.scr); plus refusals, each leaving no output. With LUMENOS_UBOOT_SANDBOX: the generated
boot.scr runs in real U-Boot 2020.04 against a GPT disk holding that partition and loads slot
a. With LUMENOS_AB_KERNEL as well (an ab1 Image): QEMU boots the disk through the real
initramfs into a probe root, which sees a per-unit firmware file through the overlay.
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('prepare', ROOT / 'image/ab/prepare-userdata.py')
P = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P)
import test_ab_uboot_sandbox as U       # noqa: E402  (GPT disk builder)

A = P.A
UUID = '5d0c9e2a-1b3f-4a6e-8c7d-2e4f6a8b0c1d'
PART_BYTES = 320 << 20            # must hold two slots + the update margin + the reserve
LBA, PART = 4096, 9
TOOLS = ('/usr/sbin/mkfs.ext4', '/usr/sbin/e2fsck', '/usr/sbin/debugfs', '/usr/sbin/dumpe2fs')
KERNEL = os.environ.get('LUMENOS_AB_KERNEL')
SANDBOX = os.environ.get('LUMENOS_UBOOT_SANDBOX')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_slot(slot, files):
    slot.mkdir(exist_ok=True)
    for name, data in files.items():
        (slot / name).write_bytes(data)
    (slot / 'slot.json').write_text(json.dumps({'schema': 1, 'layout': 'ab-1', 'files': {
        n: {'bytes': (slot / n).stat().st_size, 'sha256': sha((slot / n).read_bytes())} for n in P.SLOT_FILES}}))
    return slot


def apply(out, partition, size):
    """lemonshatter's native writer, played on a file of random bytes: only the receipt's extents."""
    receipt = json.loads((out / 'receipt.json').read_text())
    with open(partition, 'wb') as f:
        seed = os.urandom(1 << 20)
        for _ in range(size >> 20):
            f.write(seed)
    with open(out / receipt['image'], 'rb') as src, open(partition, 'r+b') as dst:
        for row in receipt['write_extents']:
            src.seek(row['offset'])
            data = src.read(row['bytes'])
            assert sha(data) == row['sha256']
            dst.seek(row['offset'])
            dst.write(data)
    return receipt


@unittest.skipUnless(all(Path(t).exists() for t in TOOLS) and shutil.which('fakeroot'), 'needs e2fsprogs + fakeroot')
class PrepareUserdata(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.slot = make_slot(self.tmp / 'slot', {'Image': b'kernel' * 1000, 'imx8mm-mirror.dtb': b'dtb' * 100,
                                                  'initrd': b'initrd' * 500, 'root.img': os.urandom(300000)})
        self.fw = self.tmp / 'nvram.txt'
        self.fw.write_bytes(b'per-unit wifi nvram\n')
        self.key = self.tmp / 'ssh_host_ed25519_key'
        self.key.write_bytes(b'PRIVATE KEY BYTES\n')
        self.out = self.tmp / 'out'

    def run_tool(self, units=(), size=PART_BYTES, lba=LBA, uuid_=UUID):
        args = ['--partition-bytes', str(size), '--userdata-lba', str(lba), '--userdata-part', str(PART),
                '--slot', str(self.slot), '--out', str(self.out)]
        if uuid_:
            args += ['--uuid', uuid_]
        for u in units:
            args += ['--unit-file', u]
        return P.main(args)

    def units(self):
        return ['%s=/usr/lib/firmware/brcm/brcmfmac43455-sdio.txt' % self.fw,
                '%s=/etc/ssh/ssh_host_ed25519_key:0600' % self.key]

    def debugfs(self, part, request):
        return subprocess.run(['/usr/sbin/debugfs', '-R', request, str(part)], capture_output=True).stdout

    def test_the_extents_over_random_bytes_make_a_complete_unit_volume(self):
        self.assertEqual(self.run_tool(self.units()), 0)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ['boot.scr', 'receipt.json', 'userdata.img'])
        part = self.tmp / 'p9'
        receipt = apply(self.out, part, PART_BYTES)
        self.assertLess(receipt['write_bytes'], PART_BYTES // 2, 'free space is not written')
        subprocess.run(['/usr/sbin/e2fsck', '-fn', str(part)], check=True, capture_output=True)
        info = subprocess.run(['/usr/sbin/dumpe2fs', '-h', str(part)], capture_output=True, text=True).stdout
        self.assertIn('Filesystem UUID:          ' + UUID, info)
        self.assertRegex(info, r'Block count:\s+%d\n' % ((PART_BYTES - (1 << 20)) // 4096))
        wanted = {'/slots/a/' + n: (self.slot / n).read_bytes() for n in (*P.SLOT_FILES, 'slot.json')}
        wanted['/data/usr/lib/firmware/upper/brcm/brcmfmac43455-sdio.txt'] = self.fw.read_bytes()
        wanted['/data/etc/upper/ssh/ssh_host_ed25519_key'] = self.key.read_bytes()
        modes = {'/data/etc/upper/ssh/ssh_host_ed25519_key': 0o600}
        for path, data in wanted.items():
            dump = self.tmp / 'dump'
            self.debugfs(part, 'dump %s %s' % (path, dump))
            self.assertEqual(dump.read_bytes(), data, path)
            dump.unlink()
            mode, uid, gid = P.inode_fields(self.debugfs(part, 'stat ' + path).decode())
            self.assertEqual((mode, uid, gid), (modes.get(path, 0o644), '0', '0'), path)
        listing = self.debugfs(part, 'ls -p /data/var/lib/lumenos').decode()
        self.assertIn('/upper/', listing)
        self.assertIn('/work/', listing)
        for rel in P.PRIVATE_CAMERA:
            self.assertEqual(P.inode_fields(self.debugfs(part, 'stat /' + rel).decode()),
                             (0o700, '0', '0'), rel)
        self.assertNotIn('/lumenos-camera/', self.debugfs(part, 'ls -p /data/var/lib').decode(),
                         'the public systemd-created symlink is never an overlay mountpoint')
        with A.Transaction(str(part), writable=False) as tx:
            _, block = A.choose(tx.read())
        self.assertEqual(A.describe(block), {'active': 'a', 'trial': None, 'tries_left': 0, 'seq': 1})
        rest = bytearray(part.read_bytes()[PART_BYTES - (1 << 20):])
        for o in A.copy_offsets(PART_BYTES):
            o -= PART_BYTES - (1 << 20)
            rest[o:o + 512] = bytes(512)
        self.assertFalse(any(rest), 'the reserve is zero apart from the control copies')
        text = (self.out / 'boot.scr').read_bytes()
        self.assertIn(('lumenos.datauuid=' + UUID).encode(), text)
        self.assertIn(b'mmc 2:9', text)
        for off in A.copy_offsets(PART_BYTES):
            self.assertIn(b'0x%x' % (LBA + off // 512), text)
        self.assertEqual(receipt['boot_scr']['sha256'], sha(text))
        self.assertEqual(receipt['slot_json_sha256'], sha((self.slot / 'slot.json').read_bytes()))
        self.assertEqual(receipt['unit_files']['/etc/ssh/ssh_host_ed25519_key'], sha(self.key.read_bytes()))

    def test_a_fresh_uuid_by_default(self):
        self.assertEqual(self.run_tool(uuid_=None), 0)
        got = json.loads((self.out / 'receipt.json').read_text())['filesystem_uuid']
        self.assertEqual(uuid.UUID(got).version, 4)

    def refused(self, *args, **kw):
        self.assertEqual(self.run_tool(*args, **kw), 1)
        self.assertFalse(self.out.exists(), 'a refusal leaves no output at all')

    def test_an_existing_output_directory_is_refused_and_left_alone(self):
        self.out.mkdir()
        (self.out / 'keep').write_text('x')
        self.assertEqual(self.run_tool(), 1)
        self.assertEqual([p.name for p in self.out.iterdir()], ['keep'])

    def test_a_tampered_slot_is_refused(self):
        (self.slot / 'initrd').write_bytes(b'initrd' * 499 + b'evil!!')
        self.refused()

    def test_a_slot_with_an_extra_file_is_refused(self):
        m = json.loads((self.slot / 'slot.json').read_text())
        m['files']['extra'] = m['files']['Image']
        (self.slot / 'slot.json').write_text(json.dumps(m))
        self.refused()

    def test_unit_files_only_land_in_persisted_directories(self):
        for dest in ('/usr/bin/evil', '/etc', '/etc/../usr/bin/x', 'etc/x', '/etc/x/', '/var/cache/x',
                     '/usr/lib/firmwarex/y', '/usr/share/lumenos/host-composition.json'):
            with self.subTest(dest=dest):
                self.refused(['%s=%s' % (self.fw, dest)])

    def test_special_modes_links_and_fifos_are_refused(self):
        self.refused(['%s=/etc/x:4755' % self.fw])
        self.refused(['%s=/etc/x:1777' % self.fw])
        os.symlink(self.fw, self.tmp / 'link')
        self.refused(['%s=/etc/x' % (self.tmp / 'link')])
        os.mkfifo(self.tmp / 'fifo')
        self.refused(['%s=/etc/x' % (self.tmp / 'fifo')])          # O_NONBLOCK: refused, not hung
        (self.slot / 'root.img').rename(self.tmp / 'real-root.img')
        os.symlink(self.tmp / 'real-root.img', self.slot / 'root.img')
        self.refused()

    def test_out_of_range_geometry_is_refused_before_anything_is_built(self):
        self.refused(lba=1 << 40)
        self.refused(lba=0)
        self.refused(size=PART_BYTES + 100)
        self.refused(size=3 << 20)

    def test_a_partition_without_room_for_two_slots_is_refused(self):
        self.slot = make_slot(self.tmp / 'big', {'Image': b'k' * (40 << 20), 'imx8mm-mirror.dtb': b'd',
                                                 'initrd': b'i', 'root.img': b'r'})
        self.refused(size=300 << 20)

    def test_a_staged_copy_changed_before_mkfs_is_caught_by_the_read_back(self):
        # code-lulu's repro: only the frozen copy changes; the receipt must not vouch for it.
        real = P.make_filesystem
        for victim in ('slots/a/slot.json', 'data/etc/upper/ssh/ssh_host_ed25519_key', 'slots/a/root.img'):
            with self.subTest(victim=victim):
                def corrupt(tree, *args, victim=victim):
                    (tree / victim).write_bytes(b'changed after freezing')
                    return real(tree, *args)
                P.make_filesystem = corrupt
                try:
                    self.refused(self.units())
                finally:
                    P.make_filesystem = real

    def test_inputs_are_read_once_so_later_source_changes_do_not_matter(self):
        real = P.make_filesystem
        def change_sources(*args):
            self.key.write_bytes(b'someone else\'s key\n')
            (self.slot / 'slot.json').write_text('{}')
            return real(*args)
        P.make_filesystem = change_sources
        try:
            self.assertEqual(self.run_tool(self.units()), 0)
        finally:
            P.make_filesystem = real
        receipt = json.loads((self.out / 'receipt.json').read_text())
        self.assertEqual(receipt['unit_files']['/etc/ssh/ssh_host_ed25519_key'], sha(b'PRIVATE KEY BYTES\n'))

    def test_short_writes_are_completed_and_zero_writes_refused(self):
        real = P.os.write
        def short(fd, data):
            return real(fd, bytes(data[:3]))           # the kernel may write less than asked
        P.os.write = short
        try:
            self.assertEqual(self.run_tool(self.units()), 0)
        finally:
            P.os.write = real
        receipt = json.loads((self.out / 'receipt.json').read_text())
        self.assertEqual(receipt['boot_scr']['sha256'], sha((self.out / 'boot.scr').read_bytes()))
        shutil.rmtree(self.out)
        P.os.write = lambda fd, data: 0
        try:
            self.refused(self.units())
        finally:
            P.os.write = real

    def test_an_image_that_ends_early_is_refused_not_hashed_forever(self):
        real = P.used_extents
        def truncate_then(image, fs_bytes):
            extents = real(image, fs_bytes)
            os.truncate(image, PART_BYTES - (2 << 20))
            return extents
        P.used_extents = truncate_then
        try:
            self.refused()
        finally:
            P.used_extents = real

    def test_a_read_that_ends_early_raises_instead_of_looping(self):
        # The image shrinks after the size check: every read past the new end returns b''.
        import signal
        image = self.tmp / 'short.img'
        with open(image, 'wb') as f:
            f.truncate(1 << 20)
        real = P.os.fstat
        P.os.fstat = lambda fd: type('S', (), {'st_size': PART_BYTES})()
        signal.signal(signal.SIGALRM, lambda *a: (_ for _ in ()).throw(TimeoutError('looped')))
        signal.alarm(10)
        try:
            with self.assertRaisesRegex(P.PrepareError, 'ended early'):
                P.extent_rows(image, [(0, 2 << 20)], PART_BYTES)
        finally:
            signal.alarm(0)
            P.os.fstat = real

    def test_bad_extents_are_refused(self):
        for bad in ([(0, 4096), (0, 4096)], [(100, 4096)], [(0, 0)], [(PART_BYTES - 4096, 8192)], [(8192, 4096), (0, 4096)]):
            with self.subTest(bad=bad):
                with self.assertRaises(P.PrepareError):
                    P.check_extents(bad, PART_BYTES)

    def test_ext4_features_are_pinned_not_the_hosts(self):
        """A host mke2fs.conf that adds or drops a feature cannot change the U-Boot-verified volume."""
        self.assertEqual(self.run_tool(), 0)                # a full build passes the read-back feature check
        tmp = self.tmp
        img = tmp / 'probe.img'
        with open(img, 'wb') as f:
            f.truncate(64 * 1024 * 1024)
        hostile = tmp / 'hostile.conf'                      # the host's own profile gains/loses features
        hostile.write_text((P.ROOT / 'image/ab/mke2fs.conf').read_text().replace(',orphan_file', ',orphan_file,verity'))
        old = os.environ.get('MKE2FS_CONFIG')
        os.environ['MKE2FS_CONFIG'] = str(hostile)          # ignored: prepare-userdata pins its own profile
        try:
            tree = tmp / 'tree'
            tree.mkdir()
            P.make_filesystem(tree, img, 64 * 1024 * 1024, str(uuid.uuid4()))
        finally:
            if old is None:
                os.environ.pop('MKE2FS_CONFIG')
            else:
                os.environ['MKE2FS_CONFIG'] = old
        P.check_features(img)                               # exactly the pinned set
        subprocess.run([P.MKFS, '-q', '-F', '-O', '^metadata_csum_seed', str(img)], check=True,
                       env={**os.environ, 'MKE2FS_CONFIG': str(P.ROOT / 'image/ab/mke2fs.conf')})
        with self.assertRaisesRegex(P.PrepareError, 'missing'):
            P.check_features(img)
        subprocess.run([P.MKFS, '-q', '-F', '-O', 'verity', str(img)], check=True,
                       env={**os.environ, 'MKE2FS_CONFIG': str(P.ROOT / 'image/ab/mke2fs.conf')})
        with self.assertRaisesRegex(P.PrepareError, 'extra'):
            P.check_features(img)

    def test_persisted_directories_match_the_initramfs(self):
        P.check_init_matches_persist()

    def test_private_directory_permission_corruption_is_caught_by_readback(self):
        real = P.make_filesystem
        def corrupt(tree, image, fs_bytes, fs_uuid):
            real(tree, image, fs_bytes, fs_uuid)
            subprocess.run([P.DEBUGFS, '-w', '-R', 'set_inode_field /data/var/lib/private mode 040755',
                            str(image)], check=True, capture_output=True)
        P.make_filesystem = corrupt
        try:
            self.refused()
        finally:
            P.make_filesystem = real


@unittest.skipUnless(SANDBOX and Path(SANDBOX).is_file() and all(Path(t).exists() for t in TOOLS)
                     and shutil.which('fakeroot'), 'set LUMENOS_UBOOT_SANDBOX')
class PreparedDiskBoots(unittest.TestCase):
    """The extents applied over random bytes, inside a GPT disk: real U-Boot, then QEMU."""
    SIZE = 512 << 20              # the QEMU slot carries a real 40 MB kernel

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.qemu = bool(KERNEL and Path(KERNEL).is_file())
        slot = cls.tmp / 'slot'
        if cls.qemu:
            slot.mkdir()
            cls.qemu_slot(slot)
            make_slot(slot, {})
        else:
            make_slot(slot, {'Image': b'kernel' * 1000, 'imx8mm-mirror.dtb': b'dtb' * 100,
                             'initrd': b'initrd' * 500, 'root.img': b'root' * 4000})
        fw = cls.tmp / 'fw.txt'
        fw.write_text('unit-firmware-ok\n')
        for iface, dev in (('host', '0'), ('mmc', '2')):
            rc = P.main(['--partition-bytes', str(cls.SIZE), '--userdata-lba', str(U.DATA_LBA),
                         '--userdata-part', '9', '--slot', str(slot), '--uuid', UUID,
                         '--out', str(cls.tmp / ('out-' + iface)), '--iface', iface, '--dev', dev,
                         '--unit-file', '%s=/usr/lib/firmware/lumenos-unit-test.txt' % fw])
            assert rc == 0
        cls.part = cls.tmp / 'p9.img'
        apply(cls.tmp / 'out-mmc', cls.part, cls.SIZE)
        old = U.DATA_SECTORS
        U.DATA_SECTORS = cls.SIZE // 512
        try:
            cls.disk = cls.tmp / 'disk.img'
            U.gpt_disk(cls.disk, cls.part)
        finally:
            U.DATA_SECTORS = old

    @classmethod
    def qemu_slot(cls, slot):
        import test_ab_initramfs_qemu as Q
        probe = cls.tmp / 'probe'
        subprocess.run(['aarch64-linux-gnu-gcc', '-static', '-O2', '-o', str(probe),
                        str(ROOT / 'tests/ab-initramfs/probe.c')], check=True)
        rootdir = cls.tmp / 'root'
        for d in ('sbin', 'etc', 'var', 'home', 'root', 'usr/lib/firmware', 'opt/lumenos', 'lumenos/userdata',
                  'proc', 'sys', 'dev', 'run', 'tmp'):
            (rootdir / d).mkdir(parents=True, exist_ok=True)
        shutil.copy(probe, rootdir / 'sbin/init')
        (rootdir / 'slot-id').write_text('a\n')
        subprocess.run(['mksquashfs', str(rootdir), str(slot / 'root.img'), '-comp', 'zstd', '-all-root',
                        '-noappend', '-quiet'], check=True)
        Q.I.main(['--out', str(slot / 'initrd')])
        shutil.copy(KERNEL, slot / 'Image')
        (slot / 'imx8mm-mirror.dtb').write_bytes(b'not used by qemu virt')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_uboot_runs_the_generated_script_and_loads_slot_a(self):
        disk = self.tmp / 'uboot-disk.img'
        shutil.copy(self.disk, disk)
        out = subprocess.run([SANDBOX, '-c', 'host bind 0 %s; load hostfs - 0x40800000 %s; source 0x40800000'
                              % (disk, self.tmp / 'out-host/boot.scr')], capture_output=True, text=True,
                             timeout=120).stdout
        self.assertEqual(re.findall(r'A/B: booting slot ([ab])', out), ['a'], out[-2000:])
        self.assertEqual(disk.read_bytes(), self.disk.read_bytes(), 'a plain boot of active a writes nothing')

    def test_qemu_boots_the_prepared_disk_and_sees_the_unit_file(self):
        if not self.qemu:
            self.skipTest('set LUMENOS_AB_KERNEL to an ab1 Image')
        text = (self.tmp / 'out-mmc/boot.scr').read_bytes().decode('latin-1')
        uuid_arg = re.search(r'lumenos\.datauuid=([0-9a-f-]{36})', text).group(1)
        disk = self.tmp / 'qemu-disk.img'
        shutil.copy(self.disk, disk)
        r = subprocess.run(['qemu-system-aarch64', '-M', 'virt', '-cpu', 'cortex-a53', '-smp', '2', '-m', '1024',
                            '-nographic', '-no-reboot', '-kernel', KERNEL, '-initrd', str(self.tmp / 'slot/initrd'),
                            '-drive', 'file=%s,if=virtio,format=raw' % disk, '-append',
                            'console=ttyAMA0 panic=-1 lumenos.slot=a lumenos.datauuid=' + uuid_arg],
                           capture_output=True, text=True, timeout=180)
        probe = dict(l[6:].split('=', 1) for l in r.stdout.splitlines()
                     if l.startswith('PROBE ') and '=' in l and not l.startswith('PROBE mount'))
        self.assertEqual(probe.get('slot-id'), 'a', r.stdout[-2000:])
        self.assertEqual(probe.get('unit-firmware'), 'unit-firmware-ok')


if __name__ == '__main__':
    unittest.main()
