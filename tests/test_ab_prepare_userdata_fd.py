#!/usr/bin/env python3
"""prepare-userdata in installer (held tool-root descriptor) mode: LUMENOS_AB_TOOL_ROOT_FD.

These tests use the producer exactly as lemonshatter's runner starts it:
/usr/bin/python3 -I -B /proc/self/fd/<root>/image/ab/prepare-userdata.py, with the root inherited and
named by the environment variable.

The positive runs rename the exported closure's whole tree away and plant a trap tree at the old
pathname: trap Python siblings that leave a marker, a different init.c PERSIST list and a hostile
mke2fs.conf. The held genuine tree must still be the one used. Every refusal case gives the
producer a held tree of marker-producing siblings: an invalid value must refuse before any of them
loads. File-only: no device, no system writes.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_ab_prepare_userdata import PART, PART_BYTES, LBA, TOOLS, UUID, make_slot, sha

ROOT = Path(__file__).resolve().parents[1]
CLOSURE = ('image/ab/prepare-userdata.py', 'image/ab/make-boot-script.py', 'image/ab/mke2fs.conf',
           'image/ab/initramfs/init.c', 'services/lumenos-ab/lumenos-abctl')
PYTHON = '/usr/bin/python3'
ENV = 'LUMENOS_AB_TOOL_ROOT_FD'


def export(tree, overrides=None):
    """A closure tree like tools/ab-1 (the six fixed files, minus the informational closure.json)."""
    for rel in CLOSURE:
        dst = tree / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        data = (overrides or {}).get(rel)
        if data is None:
            data = (ROOT / rel).read_bytes()
        dst.write_bytes(data)
    return tree


def trap_overrides(marker, include_entry=False):
    trap = ('import pathlib; pathlib.Path(%r).write_text("ran")\n' % str(marker)).encode()
    genuine_conf = (ROOT / 'image/ab/mke2fs.conf').read_text()
    genuine_init = (ROOT / 'image/ab/initramfs/init.c').read_text()
    out = {
        'image/ab/make-boot-script.py': trap,
        'services/lumenos-ab/lumenos-abctl': trap,
        'image/ab/mke2fs.conf': genuine_conf.replace(',orphan_file', ',orphan_file,verity').encode(),
        'image/ab/initramfs/init.c': genuine_init.replace('"etc"', '"etc-trap"').encode(),
    }
    if include_entry:
        out['image/ab/prepare-userdata.py'] = trap
    return out


@unittest.skipUnless(all(Path(t).exists() for t in TOOLS) and shutil.which('fakeroot') and Path(PYTHON).exists(),
                     'needs e2fsprogs + fakeroot')
class HeldToolRoot(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.marker = self.tmp / 'TRAP-RAN'
        self.slot = make_slot(self.tmp / 'slot', {'Image': b'kernel' * 1000, 'imx8mm-mirror.dtb': b'dtb' * 100,
                                                  'initrd': b'initrd' * 500, 'root.img': os.urandom(300000)})
        self.fw = self.tmp / 'nvram.txt'
        self.fw.write_bytes(b'per-unit wifi nvram\n')
        self.hostile = self.tmp / 'host.conf'
        self.hostile.write_text('[defaults]\n\tbase_features = verity\n')

    def tearDown(self):
        self.assertFalse(self.marker.exists(), 'a trap sibling ran')

    def held(self, tree, flags=os.O_RDONLY | os.O_DIRECTORY):
        fd = os.open(tree, flags)
        self.addCleanup(os.close, fd)
        return fd

    def run_producer(self, fd, env_value=None, pass_fds=None, out='out'):
        argv = [PYTHON, '-I', '-B', '/proc/self/fd/%d/image/ab/prepare-userdata.py' % fd,
                '--partition-bytes', str(PART_BYTES), '--userdata-lba', str(LBA), '--userdata-part', str(PART),
                '--uuid', UUID, '--slot', str(self.slot), '--out', str(self.tmp / out),
                '--unit-file', '%s=/usr/lib/firmware/brcm/brcmfmac43455-sdio.txt' % self.fw]
        env = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C', 'LANG': 'C',
               'MKE2FS_CONFIG': str(self.hostile), ENV: str(fd) if env_value is None else env_value}
        return subprocess.run(argv, env=env, cwd='/', capture_output=True, text=True,
                              pass_fds=(fd,) if pass_fds is None else pass_fds, timeout=600)

    def swapped_closure(self):
        """Export (with a detectable profile), hold, then make the genuine tree unreachable by any
        pathname, and plant traps at its old pathname.

        The genuine tree moves into a directory with mode 000. Resolving the held descriptor to a
        path (the old __file__.resolve() route) would then name a place nobody can traverse, while
        fd-relative access needs no ancestor permission. The exported profile also sets
        hash_alg = tea, which shows in the created superblock, so whether mkfs read the held profile
        is observable (the host's built-in defaults would give half_md4)."""
        conf = (ROOT / 'image/ab/mke2fs.conf').read_text().replace(
            '\tinode_ratio = 16384\n', '\tinode_ratio = 16384\n\thash_alg = tea\n')
        self.assertIn('hash_alg = tea', conf)
        real = export(self.tmp / 'tools', {'image/ab/mke2fs.conf': conf.encode()})
        fd = self.held(real)
        vault = self.tmp / 'vault'
        vault.mkdir()
        os.rename(self.tmp / 'tools', vault / 'moved-away')
        vault.chmod(0)
        self.addCleanup(vault.chmod, 0o700)
        export(self.tmp / 'tools', trap_overrides(self.marker))
        return fd

    def test_held_genuine_closure_is_used_after_the_old_path_is_swapped(self):
        fd = self.swapped_closure()
        r = self.run_producer(fd)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = self.tmp / 'out'
        receipt = json.loads((out / 'receipt.json').read_text())
        self.assertEqual(receipt['layout'], 'ab-1')
        self.assertEqual(receipt['unit_files'],
                         {'/usr/lib/firmware/brcm/brcmfmac43455-sdio.txt': sha(self.fw.read_bytes())})
        # The genuine profile's feature set (the producer's own check passed) and no 'verity'.
        dump = subprocess.run(['/usr/sbin/dumpe2fs', '-h', str(out / 'userdata.img')], capture_output=True,
                              text=True, check=True, env={'LC_ALL': 'C', 'PATH': '/usr/sbin:/usr/bin'}).stdout
        self.assertNotIn('verity', dump)
        self.assertIn('metadata_csum_seed', dump)
        self.assertRegex(dump, r'Default directory hash:\s+tea', 'mkfs did not read the held profile')
        # The genuine init.c PERSIST ('etc') is what placed this unit's files.
        listing = subprocess.run(['/usr/sbin/debugfs', '-R', 'ls -p /data', str(out / 'userdata.img')],
                                 capture_output=True, text=True, check=True).stdout
        self.assertIn('/etc/', listing)
        self.assertNotIn('etc-trap', listing)
        boot = (out / 'boot.scr').read_bytes()
        self.assertIn(UUID.encode(), boot)

    def test_without_the_root_descriptor_nothing_runs(self):
        """Not inherited: the entry cannot even be opened, and nothing falls back to a path."""
        fd = self.swapped_closure()
        r = self.run_producer(fd, pass_fds=(), out='out3')
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.tmp / 'out3').exists())

    def test_invalid_values_refuse_before_any_sibling_or_output_work(self):
        traps = export(self.tmp / 'trapped', trap_overrides(self.marker))
        fd = self.held(traps)
        bad = ['', 'true', 'True', 'yes', '0', '1', '2', '-%d' % fd, '+%d' % fd, ' %d' % fd, '%d ' % fd,
               '0%d' % fd, '%d.0' % fd, '0x%x' % fd, '1024', '99999999999999999999', '٣']
        for value in bad:
            with self.subTest(value=value):
                r = self.run_producer(fd, env_value=value, out='never')
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(ENV, r.stderr)
                self.assertFalse((self.tmp / 'never').exists())
        # The entry itself is genuine here; the refused descriptors point at a held tree of traps.
        genuine = export(self.tmp / 'entry')
        entry_fd = self.held(genuine)
        regular = self.held(self.tmp / 'nvram.txt', os.O_RDONLY)
        opath = self.held(traps, os.O_PATH | os.O_DIRECTORY)
        closed = os.open(traps, os.O_RDONLY | os.O_DIRECTORY)
        os.close(closed)
        for why, value, fds in (('closed', str(closed), (entry_fd,)),
                                ('regular file', str(regular), (entry_fd, regular)),
                                ('O_PATH directory', str(opath), (entry_fd, opath))):
            with self.subTest(why):
                r = self.run_producer(entry_fd, env_value=value, pass_fds=fds, out='never')
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(ENV, r.stderr)
                self.assertFalse((self.tmp / 'never').exists())

    def test_held_tree_with_a_linked_sibling_is_refused(self):
        tree = export(self.tmp / 'linked')
        abctl = tree / 'services/lumenos-ab/lumenos-abctl'
        abctl.unlink()
        trap = self.tmp / 'abctl-trap'
        trap.write_text('import pathlib; pathlib.Path(%r).write_text("ran")\n' % str(self.marker))
        os.symlink(trap, abctl)
        fd = self.held(tree)
        r = self.run_producer(fd, out='never')
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertFalse((self.tmp / 'never').exists())

    def test_no_bytecode_is_written_or_consulted(self):
        tree = export(self.tmp / 'nopyc')
        for rel in ('image/ab', 'services/lumenos-ab'):
            cache = tree / rel / '__pycache__'
            cache.mkdir()
            for name in ('make-boot-script.cpython-313.pyc', 'lumenos-abctl.cpython-313.pyc'):
                (cache / name).write_bytes(b'not bytecode')     # would crash any loader that read it
        fd = self.held(tree)
        r = subprocess.run([PYTHON, '-I', '/proc/self/fd/%d/image/ab/prepare-userdata.py' % fd, '--help'],
                           env={'PATH': '/usr/bin:/bin', ENV: str(fd)}, pass_fds=(fd,), capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        for rel in ('image/ab', 'services/lumenos-ab'):
            self.assertEqual(sorted(p.name for p in (tree / rel / '__pycache__').iterdir()),
                             ['lumenos-abctl.cpython-313.pyc', 'make-boot-script.cpython-313.pyc'])

    @unittest.skipUnless(os.geteuid() == 0, 'root-mode mkfs path needs euid 0')
    def test_root_mode_mkfs_with_the_passed_profile(self):
        fd = self.swapped_closure()
        r = self.run_producer(fd, out='root-out')
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
