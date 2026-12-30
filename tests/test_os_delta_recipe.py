"""Measurement prototype safety checks; no updater or device code is exercised."""
import copy
import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('exact_base_recipe', ROOT / 'scripts/bench/exact-base-recipe.py')
R = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(R)


class RecipeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.seed = bytes(range(32))
        self.pack = b'hello'
        self.target = self.seed[:16] + self.pack + self.seed[16:]
        self.recipe = {'schema': 1, 'algorithm': R.ALGORITHM,
                       'base': self.pin(self.seed), 'target': self.pin(self.target),
                       'pack': self.pin(self.pack),
                       'ops': [{'op': 'COPY', 'dst': 0, 'offset': 0, 'bytes': 16},
                               {'op': 'DATA', 'dst': 16, 'offset': 0, 'bytes': 5},
                               {'op': 'COPY', 'dst': 21, 'offset': 16, 'bytes': 16}]}
        self.fds = []
        self.addCleanup(self.close)
        for name, raw in [('seed', self.seed), ('pack', self.pack), ('out', b'')]:
            path = self.root / name
            path.write_bytes(raw)
            self.fds.append(os.open(path, os.O_RDWR | os.O_CLOEXEC))

    def close(self):
        for fd in self.fds:
            os.close(fd)

    @staticmethod
    def pin(raw):
        return {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}

    def offer(self, recipe):
        raw = R.canonical(recipe)
        expected = {key: self.recipe[key] for key in ('algorithm', 'base', 'target', 'pack')}
        expected['recipe'] = self.pin(raw)
        return raw, expected

    def refused_without_write(self, recipe, expected=None):
        raw, offer = self.offer(recipe)
        if expected is not None:
            offer = expected
        with mock.patch.object(R.os, 'pwrite', wraps=os.pwrite) as write, \
             mock.patch.object(R.os, 'ftruncate', wraps=os.ftruncate) as truncate:
            with self.assertRaises(R.RecipeError):
                R.apply_recipe(raw, offer, *self.fds)
            self.assertEqual(write.call_count, 0)
            self.assertEqual(truncate.call_count, 0)
        self.assertEqual(os.fstat(self.fds[2]).st_size, 0)

    def test_exact_output_and_accounting(self):
        result = R.apply_recipe(*self.offer(self.recipe), *self.fds)
        self.assertEqual((self.root / 'out').read_bytes(), self.target)
        self.assertEqual(result['reused_bytes'], 32)
        self.assertEqual(result['literal_bytes_written'], 5)
        self.assertEqual(result['output_sha256'], self.pin(self.target)['sha256'])

    def test_all_ops_checked_before_any_output_write(self):
        # The invalid operation is deliberately after two valid operations.
        # A streaming validate-and-apply implementation writes before noticing it.
        for label, edit in [
            ('overlap', lambda x: x['ops'][2].update(dst=20)),
            ('unsorted', lambda x: x['ops'].reverse()),
            ('gap', lambda x: x['ops'][2].update(dst=22)),
            ('base overrun', lambda x: x['ops'][2].update(offset=17)),
            ('pack overrun', lambda x: x['ops'][1].update(offset=1)),
            ('short coverage', lambda x: x['ops'][2].update(bytes=15)),
            ('excess coverage', lambda x: x['ops'][2].update(bytes=17)),
            ('zero length', lambda x: x['ops'][2].update(bytes=0)),
            ('negative offset', lambda x: x['ops'][2].update(offset=-1)),
            ('boolean length', lambda x: x['ops'][2].update(bytes=True)),
            ('unknown op', lambda x: x['ops'][2].update(op='UNLINK')),
        ]:
            with self.subTest(label=label):
                changed = copy.deepcopy(self.recipe)
                edit(changed)
                self.refused_without_write(changed)

    def test_header_must_equal_admitted_slot_and_base(self):
        for field in ('base', 'target', 'pack'):
            for leaf in ('bytes', 'sha256'):
                with self.subTest(field=field, leaf=leaf):
                    changed = copy.deepcopy(self.recipe)
                    changed[field][leaf] = changed[field][leaf] + 1 if leaf == 'bytes' else '0' * 64
                    self.refused_without_write(changed)

    def test_bad_outer_pin_and_algorithm(self):
        for field in ('recipe', 'base', 'target', 'pack'):
            raw, offer = self.offer(self.recipe)
            offer = copy.deepcopy(offer)
            offer[field]['sha256'] = '0' * 64
            self.refused_without_write(self.recipe, offer)
        changed = copy.deepcopy(self.recipe)
        changed['algorithm'] = 'unknown'
        self.refused_without_write(changed)

    def test_seed_and_pack_are_hashed_before_first_copy(self):
        for fd in self.fds[:2]:
            original = os.pread(fd, 1, 0)
            os.pwrite(fd, b'x', 0)
            self.refused_without_write(self.recipe)
            os.pwrite(fd, original, 0)

    def test_short_output_writes_are_completed(self):
        real = os.pwrite
        with mock.patch.object(R.os, 'pwrite', side_effect=lambda fd, raw, at: real(fd, raw[:3], at)):
            R.apply_recipe(*self.offer(self.recipe), *self.fds)
        self.assertEqual((self.root / 'out').read_bytes(), self.target)

    def test_final_output_hash_is_required(self):
        real = os.pwrite
        with mock.patch.object(R.os, 'pwrite', side_effect=lambda fd, raw, at: real(fd, bytes([raw[0] ^ 1]) + raw[1:], at)):
            with self.assertRaisesRegex(R.RecipeError, 'final target hash'):
                R.apply_recipe(*self.offer(self.recipe), *self.fds)

    def test_input_output_alias_refused_without_write(self):
        raw, offer = self.offer(self.recipe)
        with mock.patch.object(R.os, 'pwrite') as write, mock.patch.object(R.os, 'ftruncate') as truncate:
            with self.assertRaisesRegex(R.RecipeError, 'alias'):
                R.apply_recipe(raw, offer, self.fds[0], self.fds[1], self.fds[0])
            write.assert_not_called()
            truncate.assert_not_called()

    def test_json_and_resource_limits(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":1.2}', b'{"a":NaN}', b'{"a":Infinity}', b'{"a":'):
            with self.subTest(raw=raw), self.assertRaises(R.RecipeError):
                R.parse(raw)
        for key, value in [('ops', []), ('schema', True), ('schema', 2)]:
            changed = copy.deepcopy(self.recipe)
            changed[key] = value
            self.refused_without_write(changed)
        with mock.patch.object(R, 'MAX_OPS', 2):
            self.refused_without_write(self.recipe)
        with mock.patch.object(R, 'MAX_PACK', 4):
            self.refused_without_write(self.recipe)


if __name__ == '__main__':
    unittest.main()
