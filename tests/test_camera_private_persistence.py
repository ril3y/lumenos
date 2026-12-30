"""Host-only tests of the exact init helper and offline private backing modes.

The C fixture renames init's main and calls secure_dir only: it never executes init,
mounts anything, or runs the init failure/reboot path. fakeroot owns the fake uid map.
Actual systemd DynamicUser/idmap lifecycle remains a real-image qualification gate.
"""
import importlib.util
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('camera_prepare_userdata', ROOT / 'image/ab/prepare-userdata.py')
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)


class OfflineModes(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in P.PRIVATE_CAMERA:
            (self.root / name).mkdir(parents=True, exist_ok=True)
            (self.root / name).chmod(0o755)

    def test_only_private_ancestors_and_camera_roots_are_tightened(self):
        upper = self.root / P.PRIVATE_CAMERA[-2]
        child = upper / 'old-clip'
        child.write_bytes(b'previous recording')
        child.chmod(0o600)
        before = child.stat()
        unrelated = self.root / 'data/var/lib/other/upper'
        unrelated.mkdir(parents=True)
        other_mode = stat.S_IMODE(unrelated.stat().st_mode)
        P.secure_private_camera(self.root)
        self.assertTrue(all(stat.S_IMODE((self.root / name).stat().st_mode) == 0o700
                            for name in P.PRIVATE_CAMERA))
        after = child.stat()
        self.assertEqual((child.read_bytes(), after.st_mode, after.st_uid, after.st_gid),
                         (b'previous recording', before.st_mode, before.st_uid, before.st_gid))
        self.assertEqual(stat.S_IMODE(unrelated.stat().st_mode), other_mode)
        self.assertFalse((self.root / 'data/var/lib/lumenos-camera').exists())

    def test_a_link_or_file_is_refused_without_chmod_of_the_target(self):
        target = self.root / 'outside'
        target.mkdir(mode=0o755)
        camera = self.root / P.PRIVATE_CAMERA[-1]
        camera.rmdir()
        camera.symlink_to(target, target_is_directory=True)
        with self.assertRaises(P.PrepareError):
            P.secure_private_camera(self.root)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)
        camera.unlink()
        camera.write_bytes(b'not a directory')
        with self.assertRaises(P.PrepareError):
            P.secure_private_camera(self.root)


@unittest.skipUnless(shutil.which('cc') and shutil.which('fakeroot'), 'needs host cc and fakeroot')
class InitModes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        source = cls.root / 'probe.c'
        source.write_text('#define main unused_lumenos_init\n#include "' + str(ROOT / 'image/ab/initramfs/init.c') +
            '"\n#undef main\nint main(int argc, char **argv) {\n'
            'if(argc != 3) return 7;\n'
            'int root_owner = atoi(argv[2]);\n'
            'struct stat before, after; if(lstat(argv[1], &before)) return 8;\n'
            'if(S_ISDIR(before.st_mode) && chown(argv[1],61123,61124)) return 9;\n'
            'int rc=secure_dir(argv[1],root_owner);\n'
            'if(rc) return 2; if(lstat(argv[1],&after)) return 10;\n'
            'printf("%u %u %o\\n",(unsigned)after.st_uid,(unsigned)after.st_gid,after.st_mode & 07777);\n'
            'return 0; }\n')
        cls.probe = cls.root / 'probe'
        subprocess.run(['cc', '-O0', str(source), '-o', str(cls.probe)], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def probe_dir(self, path, root_owner):
        return subprocess.run(['fakeroot', str(self.probe), str(path), str(int(root_owner))],
                              capture_output=True, text=True)

    def test_root_private_parents_and_owner_preserved_upper(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            result = self.probe_dir(path, True)
            self.assertEqual((result.returncode, result.stdout), (0, '0 0 700\n'))
            result = self.probe_dir(path, False)
            self.assertEqual((result.returncode, result.stdout), (0, '61123 61124 700\n'))

    def test_symlinks_and_files_refuse_without_touching_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'target'
            target.mkdir(mode=0o755)
            link = root / 'link'
            link.symlink_to(target, target_is_directory=True)
            self.assertEqual(self.probe_dir(link, True).returncode, 2)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)
            file = root / 'file'
            file.write_bytes(b'unchanged')
            self.assertEqual(self.probe_dir(file, True).returncode, 2)
            self.assertEqual(file.read_bytes(), b'unchanged')


if __name__ == '__main__':
    unittest.main()
