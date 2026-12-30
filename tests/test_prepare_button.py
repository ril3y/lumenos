"""Button compiler policy checks; no target binary is executed."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('prepare_button_test', ROOT / 'image/prepare-button.py')
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)


class ButtonToolchain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cc, self.ld = Path(self.tmp.name) / 'gcc', Path(self.tmp.name) / 'ld'
        self.cc.write_bytes(b'compiler-fixture')
        self.ld.write_bytes(b'linker-fixture')
        self.lock = json.loads((ROOT / 'build/locks/kernel-sources.json').read_bytes())['toolchain']

    def probe(self, *, gcc=None, target=None, ld=None):
        def output(argv, **kwargs):
            self.assertEqual(kwargs['env'], P.BUILD_ENV)
            if argv[-1] == '-dumpfullversion':
                return (gcc or self.lock['gcc_version']) + '\n'
            if argv[-1] == '-dumpmachine':
                return (target or self.lock['target']) + '\n'
            if argv[-1] == '-print-prog-name=ld':
                return str(self.ld) + '\n'
            if argv[0] == str(self.ld):
                return 'GNU ld fixture ' + (ld or self.lock['binutils_version']) + '\n'
            return 'reviewed GCC fixture\n'
        return mock.patch.object(P.subprocess, 'check_output', side_effect=output)

    def test_exact_reviewed_versions_and_actual_executable_hashes_are_recorded(self):
        with self.probe():
            record = P.compiler_identity(str(self.cc), self.lock)
        self.assertEqual(record['gcc_version'], self.lock['gcc_version'])
        self.assertEqual(record['target'], self.lock['target'])
        self.assertEqual(record['gcc_sha256'], hashlib.sha256(self.cc.read_bytes()).hexdigest())
        self.assertEqual(record['ld_sha256'], hashlib.sha256(self.ld.read_bytes()).hexdigest())

    def test_other_compiler_target_or_linker_is_refused(self):
        for changes in ({'gcc': '99.0.0'}, {'target': 'x86_64-linux-gnu'}, {'ld': '0.1'}):
            with self.subTest(changes=changes), self.probe(**changes):
                with self.assertRaisesRegex(ValueError, 'differs from reviewed toolchain'):
                    P.compiler_identity(str(self.cc), self.lock)

    def test_an_unpinned_source_is_refused_before_running_a_compiler(self):
        bad = Path(self.tmp.name) / 'lock.json'
        bad.write_text(json.dumps({'inputs': {'tools/mirror-buttond/mirror-buttond.c': '0' * 64}}))
        with mock.patch.object(P, 'TOOLCHAIN_LOCK', bad), mock.patch.object(P.subprocess, 'run') as compiler:
            with self.assertRaisesRegex(ValueError, 'source differs'):
                P.build(Path(self.tmp.name))
            compiler.assert_not_called()


if __name__ == '__main__':
    unittest.main()
