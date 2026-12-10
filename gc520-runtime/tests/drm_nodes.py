"""Ordinary-tree metadata models and negative fds; no actual DRM node is opened."""
import ctypes
import errno
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

RUNTIME = Path(__file__).resolve().parents[1]

class DrmNodes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        library = Path(cls.build.name) / 'nodes.so'
        subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wconversion',
                        '-Wshadow', '-Wstrict-prototypes', '-Wmissing-prototypes', '-shared',
                        '-fPIC', str(RUNTIME / 'src/drm_nodes.c'), '-o', str(library)], check=True)
        cls.lib = ctypes.CDLL(str(library))
        cls.lib.gp_drm_select_at.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int,
                                           ctypes.c_void_p, ctypes.c_size_t]
        cls.lib.gp_drm_select_at.restype = ctypes.c_int
        cls.lib.gp_drm_check_fd.argtypes = [ctypes.c_int, ctypes.c_int]
        cls.lib.gp_drm_check_fd.restype = ctypes.c_int

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.sys = self.root / 'sys'; self.sys.mkdir()
        self.dev = self.root / 'dev'; self.dev.mkdir()
        (self.dev / 'by-path').mkdir()

    def add(self, name, driver, platform='32e00000.lcdif'):
        device = self.root / 'devices' / platform
        device.mkdir(parents=True, exist_ok=True)
        drv = self.root / 'drivers' / driver
        drv.mkdir(parents=True, exist_ok=True)
        if not (device / 'driver').is_symlink():
            (device / 'driver').symlink_to(drv)
        node = self.sys / name; node.mkdir()
        (node / 'device').symlink_to(device)
        (self.dev / name).touch()  # NOT a device node; only selector metadata is positive.

    def alias(self, name):
        (self.dev / 'by-path/platform-32e00000.lcdif-card').symlink_to('../' + name)

    def select(self, role=0, cap=4096):
        out = ctypes.create_string_buffer(cap)
        e = self.lib.gp_drm_select_at(os.fsencode(self.sys), os.fsencode(self.dev), role, out, cap)
        return e, os.fsdecode(out.value)

    def test_lcdif_card_zero_by_identity(self):
        self.add('card0', 'mxsfb'); self.add('card1', 'etnaviv', 'etnaviv'); self.alias('card0')
        self.assertEqual(self.select(), (0, str(self.dev / 'card0')))

    def test_lcdif_card_one_by_identity(self):
        self.add('card1', 'mxsfb-drm'); self.add('card0', 'etnaviv', 'etnaviv'); self.alias('card1')
        self.assertEqual(self.select(), (0, str(self.dev / 'card1')))

    def test_render_number_is_not_pinned(self):
        self.add('renderD129', 'etnaviv', 'etnaviv')
        self.assertEqual(self.select(1), (0, str(self.dev / 'renderD129')))

    def test_wrong_driver_and_platform_refuse(self):
        self.add('card0', 'mxsfb', 'not-the-lcdif'); self.alias('card0')
        self.assertEqual(self.select()[0], -errno.ENODEV)

    def test_wrong_render_driver_refuses(self):
        self.add('renderD128', 'panfrost', 'gpu')
        self.assertEqual(self.select(1)[0], -errno.ENODEV)

    def test_ambiguous_lcdif_refuses(self):
        self.add('card0', 'mxsfb'); self.add('card1', 'mxsfb'); self.alias('card0')
        self.assertEqual(self.select()[0], -errno.ENODEV)

    def test_ambiguous_render_refuses(self):
        self.add('renderD128', 'etnaviv', 'etnaviv'); self.add('renderD129', 'etnaviv', 'etnaviv')
        self.assertEqual(self.select(1)[0], -errno.ENODEV)

    def test_missing_or_wrong_by_path_refuses(self):
        self.add('card0', 'mxsfb')
        self.assertEqual(self.select()[0], -errno.ENOENT)
        (self.dev / 'card1').touch(); self.alias('card1')
        self.assertEqual(self.select()[0], -errno.ENODEV)

    def test_broken_driver_link_refuses(self):
        self.add('card0', 'mxsfb'); self.alias('card0')
        (self.root / 'devices/32e00000.lcdif/driver').unlink()
        self.assertEqual(self.select()[0], -errno.ENOENT)

    def test_noncanonical_number_and_out_of_range_refuse(self):
        self.add('card00', 'mxsfb'); self.add('card64', 'mxsfb'); self.alias('card00')
        self.assertEqual(self.select()[0], -errno.ENODEV)

    def test_small_output_refuses_without_partial_path(self):
        self.add('card0', 'mxsfb'); self.alias('card0')
        self.assertEqual(self.select(cap=1), (-errno.ENAMETOOLONG, ''))

    def test_ordinary_file_and_invalid_fd_never_become_drm(self):
        p = self.root / 'ordinary'; p.touch()
        fd = os.open(p, os.O_RDONLY)
        try:
            for role in (0, 1):
                self.assertEqual(self.lib.gp_drm_check_fd(fd, role), -errno.ENODEV)
                self.assertEqual(self.lib.gp_drm_check_fd(-1, role), -errno.EBADF)
        finally:
            os.close(fd)

if __name__ == '__main__':
    unittest.main()
