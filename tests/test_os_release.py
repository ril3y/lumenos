"""image/prepare-os-release.py: a signed OS channel for a real candidate fixture, checked as the device would."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tests'))
spec = importlib.util.spec_from_file_location('prepare_os_release', REPO / 'image/prepare-os-release.py')
P = importlib.util.module_from_spec(spec); spec.loader.exec_module(P)
import test_make_candidate as candidate  # noqa: E402  (real make-candidate fixture; fixture commit lookup)


@unittest.skipIf(shutil.which('ssh-keygen') is None, 'ssh-keygen missing')
class PrepareOsRelease(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.key = cls.tmp / 'key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(cls.key)], check=True)
        cls.signers = cls.tmp / 'allowed_signers'
        cls.signers.write_text('lumenos-release namespaces="lumenos-update,lumenos-os-update" '
                               + (cls.tmp / 'key.pub').read_text())
        cls.notes = cls.tmp / 'notes.json'
        cls.notes.write_text(json.dumps({'title': 'OS 1.1.0', 'items': ['Kernel and system update']}))
        cls.works = {}
        for version in ('1.1.0', '1.2.0-beta.1', None):
            work = candidate.build_work(cls.tmp / ('work-%s' % version), version=version)
            out = cls.tmp / ('cand-%s' % version)
            candidate.MC.make(work, out, None, 'ril3y/lumenos', candidate.COMMIT)   # tag = the slot's
            cls.works[version] = out

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def out(self, name):
        path = self.tmp / name
        shutil.rmtree(path, ignore_errors=True)
        return path

    def prepare(self, version, work_version=None, name='o'):
        work = self.works[work_version if work_version is not None else version]
        return P.prepare(work, version, self.key, self.out(name), notes=self.notes, signers=self.signers)

    def test_a_release_makes_a_signed_stable_channel_for_this_candidate(self):
        result = self.prepare('1.1.0')
        self.assertEqual((result['channel'], result['file'], result['tag']),
                         ('stable', 'image-stable.json', candidate.TAG))
        self.assertEqual(result['base_url'], 'https://github.com/ril3y/lumenos/releases/download/%s/' % candidate.TAG)
        out = self.tmp / 'o'
        self.assertEqual(sorted(p.name for p in out.iterdir()), ['image-stable.json', 'image-stable.json.sig', 'slot.json'])
        self.assertEqual(P.check_dir(out, self.works['1.1.0'], self.signers), 'image-stable.json')

    def test_a_prerelease_makes_beta(self):
        self.assertEqual(self.prepare('1.2.0-beta.1', name='b')['file'], 'image-beta.json')
        self.assertEqual(P.check_dir(self.tmp / 'b', self.works['1.2.0-beta.1'], self.signers), 'image-beta.json')

    def test_dev_builds_and_mismatched_versions_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'development build'):
            P.prepare(self.works[None], '0.0.0-dev.' + candidate.COMMIT[:12], self.key, self.out('d'),
                      notes=self.notes, signers=self.signers)
        with self.assertRaisesRegex(ValueError, "recorded version"):
            self.prepare('1.3.0', work_version='1.1.0', name='m')   # the slot records 1.1.0
        self.assertFalse((self.tmp / 'd').exists())

    def test_a_key_the_device_does_not_trust_is_refused(self):
        other = self.tmp / 'other'
        if not other.exists():
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(other)], check=True)
        with self.assertRaisesRegex(Exception, 'signature verification failed'):
            P.prepare(self.works['1.1.0'], '1.1.0', other, self.out('k'), notes=self.notes, signers=self.signers)

    def test_the_publish_gate_refuses_another_candidate_or_extra_files(self):
        self.prepare('1.1.0', name='g')
        out = self.tmp / 'g'
        with self.assertRaisesRegex(ValueError, 'not for this candidate'):
            P.check_dir(out, self.works['1.2.0-beta.1'], self.signers)
        (out / 'extra').write_text('x')
        with self.assertRaisesRegex(ValueError, 'exactly'):
            P.check_dir(out, self.works['1.1.0'], self.signers)
        (out / 'extra').unlink()
        body = out / 'image-stable.json'
        body.write_bytes(body.read_bytes().replace(b'1.1.0', b'1.1.1', 1))
        with self.assertRaisesRegex(Exception, 'signature verification failed'):
            P.check_dir(out, self.works['1.1.0'], self.signers)

    def test_the_check_dir_command_line_as_publish_candidate_runs_it(self):
        self.prepare('1.1.0', name='c')
        run = subprocess.run([sys.executable, '-I', str(REPO / 'image/prepare-os-release.py'), '--check-dir',
                              str(self.tmp / 'c'), str(self.works['1.1.0'])], capture_output=True, text=True,
                             cwd=self.tmp)
        # The shipped allowed_signers does not trust the throwaway key: refused, exit 1, no name printed.
        self.assertEqual((run.returncode, run.stdout), (1, ''))
        self.assertIn('signature verification failed', run.stderr)

    def test_publish_candidate_wires_the_gate_and_stable_latest(self):
        script = (REPO / 'image/publish-candidate.sh').read_text()
        self.assertIn('prepare-os-release.py" --check-dir "$LUMENOS_OS_CHANNEL_DIR" "$WORK"', script)
        self.assertIn('RELEASE_FLAGS=(--latest)', script)
        self.assertIn('releases/latest/download/$f', script)


if __name__ == '__main__':
    unittest.main()
