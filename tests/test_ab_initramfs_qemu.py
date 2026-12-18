"""Boot the A/B initramfs with the real Mirror ab1 kernel in QEMU, from an A/B disk.

Skipped unless LUMENOS_AB_KERNEL points at an ab1-profile Image (built with
scripts/build-kernel.py --profile mirror-cma256-ab1) and qemu-system-aarch64,
aarch64-linux-gnu-gcc, mksquashfs and mkfs.ext4 are available. The Mirror kernel has
virtio, PCI and PL011 built in, so it boots on QEMU's virt machine unchanged.

Each slot's root is a squashfs (zstd) holding a test /sbin/init (tests/ab-initramfs/
probe.c) that reports the booted system and powers off.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KERNEL = os.environ.get('LUMENOS_AB_KERNEL')
TOOLS = ('qemu-system-aarch64', 'aarch64-linux-gnu-gcc', 'mksquashfs')
_spec = importlib.util.spec_from_file_location('uboot_t', ROOT / 'tests/test_ab_uboot_sandbox.py')
U = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(U)
_spec = importlib.util.spec_from_file_location('initramfs', ROOT / 'image/ab/build-initramfs.py')
I = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(I)
SECTOR = 512
PART_BYTES = 64 << 20
UUID = '2f1c0d4e-8a3b-4c5d-9e6f-0123456789ab'
OTHER = '9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d'
DATA = 'lumenos.datauuid=' + UUID


@unittest.skipUnless(KERNEL and Path(KERNEL).is_file() and all(shutil.which(t) for t in TOOLS)
                     and Path('/usr/sbin/mkfs.ext4').exists(), 'set LUMENOS_AB_KERNEL to an ab1 Image')
class InitramfsQemu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        probe = cls.tmp / 'probe'
        subprocess.run(['aarch64-linux-gnu-gcc', '-static', '-O2', '-o', str(probe),
                        str(ROOT / 'tests/ab-initramfs/probe.c')], check=True)
        cls.initrd = cls.tmp / 'initrd'
        I.main(['--out', str(cls.initrd)])
        tree = cls.tmp / 'userdata'
        for slot in 'ab':
            rootdir = cls.tmp / ('root-' + slot)
            for d in ('sbin', 'etc', 'var', 'home', 'root', 'usr', 'opt/lumenos', 'lumenos/userdata',
                      'proc', 'sys', 'dev', 'run', 'tmp'):
                (rootdir / d).mkdir(parents=True, exist_ok=True)
            shutil.copy(probe, rootdir / 'sbin/init')
            (rootdir / 'slot-id').write_text(slot + '\n')
            (rootdir / 'etc/hostname').write_text('lumenos-' + slot + '\n')
            (tree / 'slots' / slot).mkdir(parents=True)
            subprocess.run(['mksquashfs', str(rootdir), str(tree / 'slots' / slot / 'root.img'),
                            '-comp', 'zstd', '-all-root', '-noappend', '-quiet'], check=True)
        cls.tree = tree
        cls.part = cls.make_part(tree, UUID)

    @classmethod
    def make_part(cls, tree, uuid, reserve=True):
        """A userdata partition image: ext4 with `uuid`, then (normally) the 1 MiB control reserve."""
        part = Path(tempfile.mkdtemp(dir=cls.tmp)) / 'p9'
        fs_bytes = PART_BYTES - (1 << 20 if reserve else 0)
        with open(part, 'wb') as f:
            f.truncate(fs_bytes)
        subprocess.run(['/usr/sbin/mkfs.ext4', '-q', '-F', '-L', 'LUMENOS', '-U', uuid, '-d', str(tree), str(part)],
                       check=True)
        with open(part, 'r+b') as f:
            f.truncate(PART_BYTES)
        return part

    def disk(self, part=None):
        work = Path(tempfile.mkdtemp(dir=self.tmp))
        disk = work / 'disk.img'
        old = U.DATA_SECTORS
        U.DATA_SECTORS = PART_BYTES // SECTOR
        try:
            U.gpt_disk(disk, part or self.part)
        finally:
            U.DATA_SECTORS = old
        return disk

    def boot(self, disk, cmdline, extra=()):
        drives = []
        for d in (*extra, disk):          # extra disks first: they enumerate before the real one
            drives += ['-drive', 'file=%s,if=virtio,format=raw' % d]
        result = subprocess.run(
            ['qemu-system-aarch64', '-M', 'virt', '-cpu', 'cortex-a53', '-smp', '2', '-m', '1024',
             '-nographic', '-no-reboot', '-kernel', KERNEL, '-initrd', str(self.initrd), *drives,
             '-append', 'console=ttyAMA0 panic=-1 ' + cmdline],
            capture_output=True, text=True, timeout=180)
        out = result.stdout
        probe = dict(l[6:].split('=', 1) for l in out.splitlines()
                     if l.startswith('PROBE ') and '=' in l and not l.startswith('PROBE mount'))
        mounts = [l[12:] for l in out.splitlines() if l.startswith('PROBE mount ')]
        return out, probe, mounts

    def test_boots_each_slot_with_read_only_root_and_shared_persistent_etc(self):
        disk = self.disk()
        out, p, mounts = self.boot(disk, 'lumenos.slot=a ' + DATA)
        self.assertEqual(p.get('slot-id'), 'a', out[-3000:])
        self.assertEqual(p['etc-marker-before'], '<missing>')
        self.assertEqual(p['etc-write'], 'ok')
        self.assertEqual(p['var-write'], 'ok')
        self.assertTrue(p['usr-write'].startswith('denied errno=30'), 'root is read-only (EROFS)')
        self.assertEqual(p['userdata-mounted'], 'yes')
        self.assertTrue(any(m.split()[1] == '/' and m.split()[2] == 'squashfs' and ' ro' in ' ' + m.split()[3].replace(',', ' ')
                            for m in mounts), mounts)
        self.assertTrue(any(m.split()[1] == '/etc' and m.split()[2] == 'overlay' for m in mounts), mounts)
        self.assertIn('lumenos.slot=a', p['cmdline'])
        # Second boot of a sees its own marker; then slot b shares the same /etc data.
        _, p2, _ = self.boot(disk, 'lumenos.slot=a ' + DATA)
        self.assertEqual(p2['etc-marker-before'], 'written-by-slot-a')
        self.assertEqual((p2['var-slot-before'], p2['varlog-before'], p2['nm-before']),
                         ('slot-local', 'shared', 'wifi'))
        _, p3, _ = self.boot(disk, 'lumenos.slot=b ' + DATA)
        self.assertEqual((p3['slot-id'], p3['etc-marker-before']), ('b', 'written-by-slot-a'))
        # /var is per slot (no old package state leaks); the listed subdirectories carry over.
        self.assertEqual(p3['var-slot-before'], '<missing>')
        self.assertEqual((p3['varlog-before'], p3['nm-before']), ('shared', 'wifi'))

    def test_failures_are_reported_and_reboot(self):
        disk = self.disk()
        out, p, _ = self.boot(disk, DATA)
        self.assertIn('lumenos-init: FAILED lumenos.slot=a|b missing', out)
        self.assertNotIn('slot-id', p)
        out, p, _ = self.boot(disk, 'lumenos.slot=a')
        self.assertIn('lumenos-init: FAILED lumenos.datauuid=<ext4 UUID> missing', out)
        out, p, _ = self.boot(disk, 'lumenos.slot=a lumenos.datauuid=' + OTHER)
        self.assertIn('lumenos-init: FAILED 0 filesystems with UUID ' + OTHER, out)
        out, p, _ = self.boot(disk, 'lumenos.slot=b ' + DATA)
        self.assertEqual(p.get('slot-id'), 'b')

    def test_a_decoy_partition_named_userdata_is_ignored(self):
        # Another disk, seen first, with a partition also named "userdata" and its own ext4.
        decoy = self.disk(self.make_part(self.tree, OTHER))
        out, p, mounts = self.boot(self.disk(), 'lumenos.slot=a ' + DATA, extra=(decoy,))
        self.assertEqual(p.get('slot-id'), 'a', out[-2000:])
        self.assertTrue(any(m.startswith('/dev/vdb9 /lumenos/userdata ') for m in mounts), mounts)

    def test_a_second_filesystem_with_the_same_uuid_is_refused(self):
        twin = self.disk()
        out, p, _ = self.boot(self.disk(), 'lumenos.slot=a ' + DATA, extra=(twin,))
        self.assertIn('lumenos-init: FAILED 2 filesystems with UUID ' + UUID, out)
        self.assertNotIn('slot-id', p)

    def test_a_filesystem_reaching_the_control_area_is_refused(self):
        whole = self.disk(self.make_part(self.tree, UUID, reserve=False))
        out, p, _ = self.boot(whole, 'lumenos.slot=a ' + DATA)
        self.assertIn('reaches into the boot control area', out)
        self.assertNotIn('slot-id', p)

    def test_a_special_root_img_fails_and_reboots_instead_of_hanging(self):
        tree = Path(tempfile.mkdtemp(dir=self.tmp)) / 'tree'
        shutil.copytree(self.tree, tree)
        (tree / 'slots/a/root.img').unlink()
        os.mkfifo(tree / 'slots/a/root.img')
        (tree / 'slots/b/root.img').unlink()
        (tree / 'slots/b/root.img').symlink_to('../a/root.img')
        disk = self.disk(self.make_part(tree, UUID))
        out, p, _ = self.boot(disk, 'lumenos.slot=a ' + DATA)
        self.assertIn('lumenos-init: FAILED /userdata/slots/a/root.img is not a non-empty regular file', out)
        out, p, _ = self.boot(disk, 'lumenos.slot=b ' + DATA)
        self.assertIn('lumenos-init: FAILED open root.img (no links allowed)', out)
        self.assertNotIn('slot-id', p)


if __name__ == '__main__':
    unittest.main()
