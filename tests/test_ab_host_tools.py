"""The ab-1 host-tool closure (image/ab/host-tools.py): exact files, runnable from the archive copy alone."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('ab_host_tools', ROOT / 'image/ab/host-tools.py')
H = importlib.util.module_from_spec(spec); spec.loader.exec_module(H)
sys.path.insert(0, str(ROOT / 'tests'))
import test_ab_prepare_userdata as PT  # noqa: E402  (slot fixture and geometry)


class HostTools(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.tmp)
        self.out = self.tmp / 'ab-1'

    def test_build_is_exact_and_verifies(self):
        closure = H.build(self.out)
        self.assertEqual(set(closure['files']), set(H.FILES))
        self.assertEqual(closure['receipt'], {'layout': 'ab-1', 'tool': 'image/ab/prepare-userdata.py', 'schema': 1})
        for name, digest in closure['files'].items():
            self.assertEqual(digest, H.sha256(ROOT / name))
        self.assertEqual(H.verify(self.out), closure)
        self.assertEqual(json.loads((self.out / 'closure.json').read_text()), closure)

    def test_verify_refuses_tampered_extra_missing_or_linked_files(self):
        H.build(self.out)
        (self.out / 'image/ab/mke2fs.conf').write_text('tampered')
        with self.assertRaisesRegex(ValueError, 'differs: image/ab/mke2fs.conf'):
            H.verify(self.out)
        shutil.rmtree(self.out); H.build(self.out)
        (self.out / 'extra.py').write_text('')
        with self.assertRaisesRegex(ValueError, 'file set'):
            H.verify(self.out)
        shutil.rmtree(self.out); H.build(self.out)
        (self.out / 'image/ab/initramfs/init.c').unlink()
        with self.assertRaisesRegex(ValueError, 'file set'):
            H.verify(self.out)
        shutil.rmtree(self.out); H.build(self.out)
        target = self.out / 'image/ab/make-boot-script.py'
        real = target.read_bytes(); target.unlink(); (self.tmp / 'real.py').write_bytes(real)
        target.symlink_to(self.tmp / 'real.py')
        with self.assertRaises(ValueError):
            H.verify(self.out)

    def test_verify_refuses_special_entries_and_extra_directories(self):
        import os
        H.build(self.out)
        os.mkfifo(self.out / 'image/ab/pipe')
        with self.assertRaisesRegex(ValueError, 'non-regular entry: image/ab/pipe'):
            H.verify(self.out)
        shutil.rmtree(self.out); H.build(self.out)
        (self.out / 'image/ab/empty').mkdir()
        with self.assertRaisesRegex(ValueError, 'directory set'):
            H.verify(self.out)
        shutil.rmtree(self.out); H.build(self.out)
        (self.out / 'image/link').symlink_to('ab')
        with self.assertRaisesRegex(ValueError, 'non-regular entry: image/link'):
            H.verify(self.out)

    def test_host_commands_are_declared(self):
        self.assertEqual(H.HOST['commands']['always'], ['chown'])
        self.assertEqual(H.HOST['commands']['not_root'], ['fakeroot', 'sh'])

    def test_build_refuses_an_existing_output(self):
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            H.build(self.out)

    def test_the_archive_copy_runs_on_its_own_outside_the_repository(self):
        H.build(self.out)
        slot = PT.make_slot(self.tmp / 'slot', {'Image': b'kernel' * 1000, 'imx8mm-mirror.dtb': b'dtb' * 100,
                                                'initrd': b'initrd' * 100, 'root.img': b'root' * 4000})
        result = subprocess.run([sys.executable, '-I', str(self.out / H.ENTRY),
                                 '--partition-bytes', str(PT.PART_BYTES), '--userdata-lba', str(PT.LBA),
                                 '--userdata-part', str(PT.PART), '--slot', str(slot), '--out', str(self.tmp / 'vol')],
                                cwd=self.tmp, capture_output=True, text=True, timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads((self.tmp / 'vol/receipt.json').read_text())
        self.assertEqual((receipt['layout'], receipt['schema']), ('ab-1', 1))


if __name__ == '__main__':
    unittest.main()
