import importlib.util
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


STAGE = load('stage_overlay', 'image/stage-overlay.py')
PROFILE = load('stage_overlay_profile', 'image/check-image-profile.py')


class StageOverlay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.overlay, self.root = base / 'overlay', base / 'root'
        self.root.mkdir()
        old = os.umask(0o002)
        self.addCleanup(os.umask, old)
        for rel in STAGE.DEBUG_ONLY:
            self.put(rel, b'debug\n')
        self.put('usr/local/sbin/tool', b'#!/bin/sh\n', 0o775)
        self.put('etc/lumenos/conf.json', b'{}\n', 0o664)
        self.put('usr/local/sbin/__pycache__/tool.cpython-313.pyc', b'x')
        self.put('usr/local/lib/x/stale.pyc', b'x')
        (self.overlay / 'etc/link').symlink_to('/etc/lumenos/conf.json')

    def put(self, rel, data, mode=0o664):
        path = self.overlay / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode)

    def test_release_drops_debug_and_pycache_and_normalizes_modes(self):
        STAGE.stage(self.overlay, self.root, 'release')
        for rel in STAGE.DEBUG_ONLY:
            self.assertFalse(os.path.lexists(self.root / rel), rel)
        self.assertFalse((self.root / 'usr/local/sbin/__pycache__').exists())
        self.assertFalse((self.root / 'usr/local/lib/x/stale.pyc').exists())
        self.assertEqual(stat.S_IMODE((self.root / 'usr/local/sbin/tool').stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((self.root / 'etc/lumenos/conf.json').stat().st_mode), 0o644)
        for dirpath, dirnames, _ in os.walk(self.root):
            for name in dirnames:
                self.assertEqual(stat.S_IMODE((Path(dirpath) / name).lstat().st_mode), 0o755, name)
        self.assertEqual(os.readlink(self.root / 'etc/link'), '/etc/lumenos/conf.json')

    def test_debug_flavor_keeps_debug_files(self):
        STAGE.stage(self.overlay, self.root, 'debug')
        for rel in STAGE.DEBUG_ONLY:
            self.assertTrue((self.root / rel).is_file(), rel)

    def test_existing_writable_parent_is_tightened_and_symlinked_parent_refused(self):
        (self.root / 'usr').mkdir(mode=0o775)
        (self.root / 'usr').chmod(0o775)
        STAGE.stage(self.overlay, self.root, 'release')
        self.assertEqual(stat.S_IMODE((self.root / 'usr').stat().st_mode), 0o755)
        other = Path(self.tmp.name) / 'root2'
        other.mkdir()
        (other / 'elsewhere').mkdir()
        (other / 'etc').symlink_to('elsewhere')
        with self.assertRaisesRegex(ValueError, 'symlink'):
            STAGE.stage(self.overlay, other, 'release')

    def test_stale_debug_list_fails(self):
        (self.overlay / STAGE.DEBUG_ONLY[0]).unlink()
        with self.assertRaisesRegex(ValueError, 'DEBUG_ONLY'):
            STAGE.plan(self.overlay, 'release')
        with self.assertRaises(ValueError):
            STAGE.plan(self.overlay, 'shipping')

    def test_profile_list_matches_and_real_overlay_debug_files_exist(self):
        self.assertEqual(tuple(STAGE.DEBUG_ONLY), tuple(PROFILE.DEBUG_ONLY_FILES))
        entries = dict(STAGE.plan(REPO / 'rootfs/overlay', 'release'))
        for rel in STAGE.DEBUG_ONLY:
            self.assertNotIn(rel, entries)
        self.assertFalse(any('__pycache__' in rel or rel.endswith('.pyc') for rel in entries))

    def test_build_image_uses_staging_and_passes_flavor(self):
        text = (REPO / 'image/build-image.sh').read_text()
        self.assertNotIn('cp -a --no-preserve=ownership "$REPO/rootfs/overlay/."', text)
        self.assertIn('image/stage-overlay.py" --overlay "$REPO/rootfs/overlay" --root "$ROOT" --flavor "$IMAGE_FLAVOR"', text)
        self.assertIn('--flavor "$IMAGE_FLAVOR" --manifest', text)
        self.assertIn('IMAGE_FLAVOR=${LUMENOS_IMAGE_FLAVOR:-release}', text)
        subprocess.run(['bash', '-n', str(REPO / 'image/build-image.sh')], check=True)


if __name__ == '__main__':
    unittest.main()
