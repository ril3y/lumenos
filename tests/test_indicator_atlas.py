import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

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
        self.assertEqual(hashlib.sha256(self.raw).hexdigest(),
                         '140060f92348a187eac6de7c9eb61607924138c05058290af45c6342b424bbd2')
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

    def test_wrong_render_is_refused_against_golden_not_self_attested(self):
        with tempfile.TemporaryDirectory() as name:
            with mock.patch.object(A, 'atlas', return_value=bytes(A.BYTES)):
                with self.assertRaisesRegex(ValueError, 'golden'):
                    A.prepare(Path(name))

    def test_raw_and_metadata_pins_are_independently_required(self):
        good = {A.RAW_PATH: self.raw, A.META_PATH: json.dumps(A.expected_pin()).encode()}
        self.assertEqual(A.mismatches(good.get), [])
        bad_raw = {**good, A.RAW_PATH: bytes([self.raw[0] ^ 1]) + self.raw[1:]}
        self.assertEqual(A.mismatches(bad_raw.get), [A.RAW_PATH])
        bad_meta = {**good, A.META_PATH: json.dumps({**A.expected_pin(), 'sha256': '0' * 64}).encode()}
        self.assertEqual(A.mismatches(bad_meta.get), [A.META_PATH])

    def test_slot_control_inventory_checks_the_atlas_pin(self):
        spec = importlib.util.spec_from_file_location('atlas_slot_test', ROOT / 'image/ab/build-slot.py')
        slot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(slot)
        files = {'usr/local/lib/lumenos-control/native_ownership.py': b'declared',
                 slot.CONTROL_BACKEND: b'{"os":{}}',
                 A.RAW_PATH: self.raw, A.META_PATH: json.dumps(A.expected_pin()).encode()}
        self.assertNotIn(A.RAW_PATH, slot.control_pin_mismatches(files.get))
        files[A.RAW_PATH] = bytes([self.raw[0] ^ 1]) + self.raw[1:]
        self.assertIn(A.RAW_PATH, slot.control_pin_mismatches(files.get))

    def test_image_profile_refuses_self_consistent_but_wrong_artwork(self):
        spec = importlib.util.spec_from_file_location('atlas_profile_test', ROOT / 'image/check-image-profile.py')
        profile = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(profile)
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            A.prepare(root)
            self.assertEqual(profile.indicator_atlas(root, owner=root.stat().st_uid)['sha256'],
                             '140060f92348a187eac6de7c9eb61607924138c05058290af45c6342b424bbd2')
            raw = root / A.RAW_PATH
            changed = bytes([raw.read_bytes()[0] ^ 1]) + raw.read_bytes()[1:]
            raw.write_bytes(changed)
            (root / A.META_PATH).write_text(json.dumps({'schema': 1, 'bytes': len(changed),
                                                       'sha256': hashlib.sha256(changed).hexdigest()}))
            with self.assertRaisesRegex(ValueError, 'committed pin'):
                profile.indicator_atlas(root, owner=root.stat().st_uid)


if __name__ == '__main__':
    unittest.main()
