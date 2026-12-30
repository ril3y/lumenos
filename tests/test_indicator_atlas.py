import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('atlas_test', ROOT / 'image/prepare-indicator-atlas.py')
A = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(A)


class Atlas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = A.atlas()

    def test_exact_planes_premultiplication_and_protected_geometry(self):
        plane = 1080 * 84 * 4
        self.assertEqual(len(self.raw), 1088640)
        self.assertEqual(self.raw[:plane], bytes(plane))
        self.assertNotEqual(self.raw[plane:plane * 2], self.raw[plane * 2:])
        for offset in range(0, len(self.raw), 4):
            b, g, r, alpha = self.raw[offset:offset + 4]
            self.assertLessEqual(max(b, g, r), alpha)
        # The logical bottom glyph remains inside the padded protected band; no top-edge glyph.
        for p in (1, 2):
            self.assertEqual(self.raw[p * plane:p * plane + 24 * 1080 * 4], bytes(24 * 1080 * 4))
            self.assertEqual(self.raw[(p * 84 + 54) * 1080 * 4 + 540 * 4 + 3], 255)

    def test_generation_is_deterministic_and_pin_describes_actual_bytes(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            first = A.prepare(root)
            second = A.prepare(root)
            self.assertEqual(first, second)
            path = root / 'usr/share/lumenos/gc520'
            raw = (path / 'indicator-atlas.argb').read_bytes()
            self.assertEqual(raw, self.raw)
            self.assertEqual(json.loads((path / 'indicator-atlas.json').read_bytes()),
                             {'schema': 1, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})

    def test_symlinked_target_is_refused_without_touching_victim(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            victim = root / 'victim'
            victim.write_bytes(b'untouched')
            dest = root / 'usr/share/lumenos/gc520'
            dest.mkdir(parents=True)
            (dest / 'indicator-atlas.argb').symlink_to(victim)
            with self.assertRaisesRegex(ValueError, 'symlink'):
                A.prepare(root)
            self.assertEqual(victim.read_bytes(), b'untouched')


if __name__ == '__main__':
    unittest.main()
