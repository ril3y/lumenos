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

    def resign(self, out, edit):
        body = out / 'image-stable.json'
        data = json.loads(body.read_text())
        edit(data)
        body.write_text(json.dumps(data))
        Path(str(body) + '.sig').unlink()
        subprocess.run(['ssh-keygen', '-Y', 'sign', '-q', '-f', str(self.key), '-n', 'lumenos-os-update', str(body)],
                       check=True)

    def test_the_gate_refuses_validly_signed_channels_that_would_not_install_from_this_release(self):
        cases = {
            'version': (lambda d: d.update(version='1.9.0'), 'slot.json version disagrees|records version'),
            'tag': (lambda d: d.update(tag='wrong-tag'), 'not the candidate tag'),
            'slot-url': (lambda d: d['slot'].update(url='https://example.invalid/not-this-release/slot.json'),
                         'does not install from this release'),
            'base-url': (lambda d: d.update(base_url='https://example.invalid/'), 'does not install from this release'),
            'channel-field': (lambda d: d.update(channel='beta'), 'image-stable.json \\(channel stable\\)'),
            'prerelease-in-stable': (lambda d: d.update(version='1.1.0-rc.1'), 'disagrees|records version|image-stable'),
        }
        for name, (edit, message) in cases.items():
            with self.subTest(name):
                self.prepare('1.1.0', name='r')
                self.resign(self.tmp / 'r', edit)
                with self.assertRaisesRegex(Exception, message):
                    P.check_dir(self.tmp / 'r', self.works['1.1.0'], self.signers)

    def test_the_gate_reauthenticates_the_flat_slot_through_the_archive(self):
        self.prepare('1.1.0', name='f')
        flat = self.works['1.1.0'] / 'ab-slot/initrd'
        original = flat.read_bytes()
        try:
            flat.write_bytes(b'swapped')
            with self.assertRaisesRegex(Exception, 'is not the archived'):
                P.check_dir(self.tmp / 'f', self.works['1.1.0'], self.signers)
        finally:
            flat.write_bytes(original)

    def test_publish_candidate_end_to_end_with_fake_gh_and_curl(self):
        """The real script, no network: gh and curl are fakes that record calls and serve back what
        was uploaded, so the stable path's flags, assets and latest read-back run for real."""
        work = self.tmp / 'pub-work'
        shutil.rmtree(work, ignore_errors=True)
        shutil.copytree(self.works['1.1.0'], work)
        self.prepare('1.1.0', name='p')
        signers_backup = P.SIGNERS.read_bytes()
        bin_dir, store = self.tmp / 'bin', self.tmp / 'store'
        shutil.rmtree(bin_dir, ignore_errors=True); shutil.rmtree(store, ignore_errors=True)
        bin_dir.mkdir(); store.mkdir()
        desc = json.loads((work / 'candidate-descriptor.json').read_text())
        (bin_dir / 'gh').write_text('''#!/bin/sh
echo "gh $*" >> "%(store)s/calls"
case "$1 $2" in
  "api repos/"*) echo %(commit)s ;;
  "release create") shift 2; for a in "$@"; do [ -f "$a" ] && cp "$a" "%(store)s/"; done ;;
  "release download") cp "%(store)s/$7" "$9/" ;;
  "release upload") ;;
esac
''' % {'store': store, 'commit': desc['source_commit']})
        (bin_dir / 'curl').write_text('''#!/bin/sh
echo "curl $*" >> "%(store)s/calls"
cp "%(store)s/$(basename "$2")" "$4"
''' % {'store': store})
        for f in ('gh', 'curl'):
            (bin_dir / f).chmod(0o755)
        notes = self.tmp / 'notes.md'; notes.write_text('OS 1.1.0\n')
        env = {**__import__('os').environ, 'PATH': '%s:%s' % (bin_dir, __import__('os').environ['PATH']),
               'LUMENOS_OS_CHANNEL_DIR': str(self.tmp / 'p')}
        try:
            P.SIGNERS.write_bytes(self.signers.read_bytes())   # the throwaway key stands in for the release key
            run = subprocess.run(['bash', str(REPO / 'image/publish-candidate.sh'), str(work), str(notes)],
                                 env=env, capture_output=True, text=True, timeout=300)
        finally:
            P.SIGNERS.write_bytes(signers_backup)
        self.assertEqual(run.returncode, 0, run.stderr)
        calls = (store / 'calls').read_text()
        create = [l for l in calls.splitlines() if l.startswith('gh release create')][0]
        self.assertIn('--latest', create)
        self.assertNotIn('--prerelease', create)
        self.assertIn('image-stable.json', create)
        self.assertIn('image-stable.json.sig', create)
        self.assertIn('releases/latest/download/image-stable.json', calls)
        self.assertIn('releases/latest/download/image-stable.json.sig', calls)
        # Without the channel: unchanged pre-release behaviour.
        (store / 'calls').unlink()
        env.pop('LUMENOS_OS_CHANNEL_DIR')
        run = subprocess.run(['bash', str(REPO / 'image/publish-candidate.sh'), str(work), str(notes)],
                             env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        create = [l for l in (store / 'calls').read_text().splitlines() if l.startswith('gh release create')][0]
        self.assertIn('--prerelease', create)
        self.assertNotIn('image-stable.json', create)


if __name__ == '__main__':
    unittest.main()
