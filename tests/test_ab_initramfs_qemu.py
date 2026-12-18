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
        cls.part = cls.tmp / 'p9'
        with open(cls.part, 'wb') as f:
            f.truncate(U.DATA_SECTORS * SECTOR * 4)
        subprocess.run(['/usr/sbin/mkfs.ext4', '-q', '-F', '-L', 'LUMENOS', '-d', str(tree), str(cls.part)], check=True)

    def disk(self):
        work = Path(tempfile.mkdtemp(dir=self.tmp))
        disk = work / 'disk.img'
        old = U.DATA_SECTORS
        U.DATA_SECTORS = old * 4
        try:
            U.gpt_disk(disk, self.part)
        finally:
            U.DATA_SECTORS = old
        return disk

    def boot(self, disk, cmdline):
        result = subprocess.run(
            ['qemu-system-aarch64', '-M', 'virt', '-cpu', 'cortex-a53', '-smp', '2', '-m', '1024',
             '-nographic', '-no-reboot', '-kernel', KERNEL, '-initrd', str(self.initrd),
             '-drive', 'file=%s,if=virtio,format=raw' % disk,
             '-append', 'console=ttyAMA0 panic=-1 ' + cmdline],
            capture_output=True, text=True, timeout=180)
        out = result.stdout
        probe = dict(l[6:].split('=', 1) for l in out.splitlines()
                     if l.startswith('PROBE ') and '=' in l and not l.startswith('PROBE mount'))
        mounts = [l[12:] for l in out.splitlines() if l.startswith('PROBE mount ')]
        return out, probe, mounts

    def test_boots_each_slot_with_read_only_root_and_shared_persistent_etc(self):
        disk = self.disk()
        out, p, mounts = self.boot(disk, 'lumenos.slot=a lumenos.datalabel=userdata')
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
        _, p2, _ = self.boot(disk, 'lumenos.slot=a')
        self.assertEqual(p2['etc-marker-before'], 'written-by-slot-a')
        self.assertEqual((p2['var-slot-before'], p2['varlog-before'], p2['nm-before']),
                         ('slot-local', 'shared', 'wifi'))
        _, p3, _ = self.boot(disk, 'lumenos.slot=b')
        self.assertEqual((p3['slot-id'], p3['etc-marker-before']), ('b', 'written-by-slot-a'))
        # /var is per slot (no old package state leaks); the listed subdirectories carry over.
        self.assertEqual(p3['var-slot-before'], '<missing>')
        self.assertEqual((p3['varlog-before'], p3['nm-before']), ('shared', 'wifi'))

    def test_failures_are_reported_and_reboot(self):
        disk = self.disk()
        out, p, _ = self.boot(disk, 'lumenos.datalabel=userdata')
        self.assertIn('lumenos-init: FAILED lumenos.slot=a|b missing', out)
        self.assertNotIn('slot-id', p)
        out, p, _ = self.boot(disk, 'lumenos.slot=a lumenos.datalabel=nosuchlabel')
        self.assertIn('lumenos-init: FAILED 0 partitions named nosuchlabel', out)
        out, p, _ = self.boot(disk, 'lumenos.slot=b')
        self.assertEqual(p.get('slot-id'), 'b')


if __name__ == '__main__':
    unittest.main()
