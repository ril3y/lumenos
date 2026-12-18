"""image/ab/prepare-userdata.py: the per-unit half of an ab-1 install.

Always: prepares a sparse partition image from a small fake slot and checks it from outside
(e2fsck, the superblock, the files and owners, the control block, boot.scr), plus refusals.
With LUMENOS_UBOOT_SANDBOX: the generated boot.scr runs in real U-Boot 2020.04 against a GPT
disk holding the prepared partition, and loads slot a. With LUMENOS_AB_KERNEL as well (an ab1
Image): QEMU boots that disk through the real initramfs into a probe root, which sees the
per-unit firmware file through the /usr/lib/firmware overlay.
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
PART_BYTES = 320 << 20            # sparse; must hold two slots + the update margin + the reserve
LBA, PART = 4096, 9
TOOLS = ('/usr/sbin/mkfs.ext4', '/usr/sbin/e2fsck', '/usr/sbin/debugfs')
KERNEL = os.environ.get('LUMENOS_AB_KERNEL')


def sha(data):
    return hashlib.sha256(data).hexdigest()


@unittest.skipUnless(all(Path(t).exists() for t in TOOLS) and shutil.which('fakeroot'), 'needs e2fsprogs + fakeroot')
class PrepareUserdata(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.slot = self.make_slot({'Image': b'kernel' * 1000, 'imx8mm-mirror.dtb': b'dtb' * 100,
                                    'initrd': b'initrd' * 500, 'root.img': b'root' * 4000})
        self.fw = self.tmp / 'nvram.txt'
        self.fw.write_bytes(b'per-unit wifi nvram\n')
        self.key = self.tmp / 'ssh_host_ed25519_key'
        self.key.write_bytes(b'PRIVATE KEY BYTES\n')

    def make_slot(self, files, where='slot'):
        slot = self.tmp / where
        slot.mkdir()
        for name, data in files.items():
            (slot / name).write_bytes(data)
        (slot / 'slot.json').write_text(json.dumps({'schema': 1, 'layout': 'ab-1', 'files': {
            n: {'bytes': len(d), 'sha256': sha(d)} for n, d in files.items()}}))
        return slot

    def partition(self, size=PART_BYTES):
        part = self.tmp / 'p9.img'
        with open(part, 'wb') as f:
            f.truncate(size)
        return part

    def run_tool(self, part, units=(), extra=(), uuid_=UUID):
        args = ['--partition', str(part), '--userdata-lba', str(LBA), '--userdata-part', str(PART),
                '--slot', str(self.slot), '--boot-scr', str(self.tmp / 'boot.scr'),
                '--receipt', str(self.tmp / 'receipt.json'), *extra]
        if uuid_:
            args += ['--uuid', uuid_]
        for u in units:
            args += ['--unit-file', u]
        return P.main(args)

    def units(self):
        return ['%s=/usr/lib/firmware/brcm/brcmfmac43455-sdio.txt' % self.fw,
                '%s=/etc/ssh/ssh_host_ed25519_key:0600' % self.key,
                '%s=/usr/lib/firmware/lumenos-unit-test.txt' % self.fw]

    def test_prepares_and_reads_back_a_complete_unit_volume(self):
        part = self.partition()
        self.assertEqual(self.run_tool(part, self.units()), 0)
        receipt = json.loads((self.tmp / 'receipt.json').read_text())
        self.assertEqual((receipt['partition_bytes'], receipt['filesystem_bytes']),
                         (PART_BYTES, PART_BYTES - (1 << 20)))
        self.assertEqual(receipt['filesystem_uuid'], UUID)
        self.assertEqual(os.path.getsize(part), PART_BYTES, 'mkfs never resizes the partition')
        subprocess.run(['/usr/sbin/e2fsck', '-fn', str(part)], check=True, capture_output=True)
        info = subprocess.run(['/usr/sbin/dumpe2fs', '-h', str(part)], capture_output=True, text=True).stdout
        self.assertIn('Filesystem UUID:          ' + UUID, info)
        self.assertRegex(info, r'Block count:\s+%d\n' % ((PART_BYTES - (1 << 20)) // 4096))
        ls = lambda p: subprocess.run(['/usr/sbin/debugfs', '-R', 'ls -p ' + p, str(part)],
                                      capture_output=True, text=True).stdout
        self.assertEqual(sorted(re.findall(r'/\d+/\d+/0/0/([^/]+)/', ls('/slots/a'))),
                         ['.', '..', 'Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img', 'slot.json'])
        self.assertIn('/0/0/brcmfmac43455-sdio.txt/', ls('/data/usr/lib/firmware/upper/brcm'))
        self.assertIn('100600/0/0/ssh_host_ed25519_key/', ls('/data/etc/upper/ssh'))
        for d in P.PERSIST:
            self.assertIn('/work/', ls('/data/' + d), d)
        with A.Transaction(str(part), writable=False) as tx:
            _, block = A.choose(tx.read())
        self.assertEqual(A.describe(block), {'active': 'a', 'trial': None, 'tries_left': 0, 'seq': 1})
        text = (self.tmp / 'boot.scr').read_bytes()
        self.assertIn(('lumenos.datauuid=' + UUID).encode(), text)
        for lba in A.copy_offsets(PART_BYTES):
            self.assertIn(b'%x' % (LBA + lba // 512), text)
        self.assertIn(b'mmc 2:9', text)
        self.assertEqual(receipt['boot_scr_sha256'], sha(text))
        self.assertEqual(receipt['unit_files']['/etc/ssh/ssh_host_ed25519_key'], sha(self.key.read_bytes()))

    def test_old_data_on_the_partition_is_replaced(self):
        # A real partition holds whatever was there before: stale control copies included.
        part = self.partition()
        with open(part, 'r+b') as f:
            for off in (0, 1024, PART_BYTES - (1 << 20), *A.copy_offsets(PART_BYTES), PART_BYTES - 4096):
                f.seek(off)
                f.write(A.pack(b'b', b'a', 3, 77) + os.urandom(3584))
        self.assertEqual(self.run_tool(part), 0)
        with A.Transaction(str(part), writable=False) as tx:
            data = tx.read()
        self.assertEqual(A.describe(A.choose(data)[1]), {'active': 'a', 'trial': None, 'tries_left': 0, 'seq': 1})
        with open(part, 'rb') as f:
            f.seek(PART_BYTES - (1 << 20))
            tail = bytearray(f.read())
        for off in A.copy_offsets(PART_BYTES):
            tail[off - (PART_BYTES - (1 << 20)):][:512] = bytes(512)
        tail[0:512] = bytes(512)
        self.assertFalse(any(tail), 'the reserved tail is zero apart from the control copies')

    def test_a_fresh_uuid_by_default(self):
        part = self.partition()
        self.assertEqual(self.run_tool(part, uuid_=None), 0)
        got = json.loads((self.tmp / 'receipt.json').read_text())['filesystem_uuid']
        self.assertEqual(uuid.UUID(got).version, 4)
        self.assertNotEqual(got, UUID)

    def refused(self, part, units=(), extra=()):
        self.assertEqual(self.run_tool(part, units, extra), 1)
        self.assertFalse((self.tmp / 'receipt.json').exists())
        with open(part, 'rb') as f:
            self.assertFalse(any(f.read()), 'nothing was written to the partition')

    def test_a_tampered_slot_is_refused_before_any_write(self):
        (self.slot / 'root.img').write_bytes(b'root' * 3999 + b'evil')
        self.refused(self.partition())

    def test_a_slot_with_an_extra_or_missing_file_is_refused(self):
        manifest = json.loads((self.slot / 'slot.json').read_text())
        manifest['files']['extra'] = manifest['files']['Image']
        (self.slot / 'slot.json').write_text(json.dumps(manifest))
        self.refused(self.partition())

    def test_unit_files_only_land_in_persisted_directories(self):
        for dest in ('/usr/bin/evil', '/etc', '/etc/../usr/bin/x', 'etc/x', '/etc/x/', '/var/cache/x',
                     '/usr/lib/firmwarex/y'):
            with self.subTest(dest=dest):
                self.refused(self.partition(), ['%s=%s' % (self.fw, dest)])

    def test_setuid_modes_and_non_regular_sources_are_refused(self):
        self.refused(self.partition(), ['%s=/etc/x:4755' % self.fw])
        os.symlink(self.fw, self.tmp / 'link')
        self.refused(self.partition(), ['%s=/etc/x' % (self.tmp / 'link')])

    def test_a_partition_without_room_for_two_slots_is_refused(self):
        self.slot = self.make_slot({'Image': b'k' * (40 << 20), 'imx8mm-mirror.dtb': b'd',
                                    'initrd': b'i', 'root.img': b'r'}, 'big')
        self.refused(self.partition(300 << 20))

    def test_persisted_directories_match_the_initramfs(self):
        P.check_init_matches_persist()


SANDBOX = os.environ.get('LUMENOS_UBOOT_SANDBOX')
BIG_PART = 512 << 20              # the QEMU slot carries a real 40 MB kernel


@unittest.skipUnless(SANDBOX and Path(SANDBOX).is_file() and all(Path(t).exists() for t in TOOLS)
                     and shutil.which('fakeroot'), 'set LUMENOS_UBOOT_SANDBOX')
class PreparedDiskBoots(unittest.TestCase):
    """The prepared partition, inside a GPT disk, through the real U-Boot and (optionally) QEMU."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        slot = cls.tmp / 'slot'
        slot.mkdir()
        if KERNEL and Path(KERNEL).is_file():
            cls.qemu = True
            files = cls.qemu_slot(slot)
        else:
            cls.qemu = False
            files = {'Image': b'kernel' * 1000, 'imx8mm-mirror.dtb': b'dtb' * 100,
                     'initrd': b'initrd' * 500, 'root.img': b'root' * 4000}
            for n, d in files.items():
                (slot / n).write_bytes(d)
        (slot / 'slot.json').write_text(json.dumps({'schema': 1, 'layout': 'ab-1', 'files': {
            n: {'bytes': (slot / n).stat().st_size, 'sha256': sha((slot / n).read_bytes())} for n in files}}))
        fw = cls.tmp / 'fw.txt'
        fw.write_text('unit-firmware-ok\n')
        cls.part = cls.tmp / 'p9.img'
        with open(cls.part, 'wb') as f:
            f.truncate(BIG_PART)
        cls.scr = {}
        for iface, dev in (('host', '0'), ('mmc', '2')):
            rc = P.main(['--partition', str(cls.part), '--userdata-lba', str(U.DATA_LBA), '--userdata-part', '9',
                         '--slot', str(slot), '--uuid', UUID, '--boot-scr', str(cls.tmp / ('boot-%s.scr' % iface)),
                         '--receipt', str(cls.tmp / 'receipt.json'), '--iface', iface, '--dev', dev,
                         '--unit-file', '%s=/usr/lib/firmware/lumenos-unit-test.txt' % fw])
            assert rc == 0
        old = U.DATA_SECTORS
        U.DATA_SECTORS = BIG_PART // 512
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
        return ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_uboot_runs_the_generated_script_and_loads_slot_a(self):
        disk = self.tmp / 'uboot-disk.img'
        shutil.copy(self.disk, disk)
        out = subprocess.run([SANDBOX, '-c', 'host bind 0 %s; load hostfs - 0x40800000 %s; source 0x40800000'
                              % (disk, self.tmp / 'boot-host.scr')], capture_output=True, text=True,
                             timeout=120).stdout
        self.assertEqual(re.findall(r'A/B: booting slot ([ab])', out), ['a'], out[-2000:])
        self.assertEqual(disk.read_bytes(), self.disk.read_bytes(), 'a plain boot of active a writes nothing')

    def test_qemu_boots_the_prepared_disk_and_sees_the_unit_file(self):
        if not self.qemu:
            self.skipTest('set LUMENOS_AB_KERNEL to an ab1 Image')
        text = (self.tmp / 'boot-mmc.scr').read_bytes().decode('latin-1')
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
