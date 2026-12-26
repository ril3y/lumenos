"""lumenos-wakeword packaging: unit sandbox lint, Services registry entry, staging with
model hash checks, and no model/audio binaries in git. Stdlib only."""
import configparser
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from wakeword_support import HAVE_RUNTIME, REPO, SERVICE, WAKEWORD_ROOT, WAKEWORD_RUNTIME, load_tool

UNIT = SERVICE / 'lumenos-wakeword.service'


def unit_items(path):
    """systemd unit -> {section: [(key, value), ...]} keeping repeated keys."""
    out, section = {}, None
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith(('#', ';')):
            continue
        if line.startswith('['):
            section = line.strip('[]')
            out.setdefault(section, [])
            continue
        key, value = line.split('=', 1)
        out[section].append((key, value))
    return out


class UnitTests(unittest.TestCase):
    def setUp(self):
        self.unit = unit_items(UNIT)
        self.svc = dict(self.unit['Service'])

    def values(self, section, key):
        return [v for k, v in self.unit[section] if k == key]

    def test_off_by_default(self):
        conds = self.values('Unit', 'ConditionPathExists')
        self.assertIn('/etc/lumenos/wakeword.json', conds)
        self.assertIn('/etc/lumenos/sensors/enable-wakeword', conds)
        self.assertFalse(any(k.startswith(('Requires', 'RequiredBy', 'Before')) for k, _ in self.unit['Unit']))

    def test_dedicated_user_audio_only(self):
        self.assertEqual(self.svc['User'], 'lumenos-wakeword')
        self.assertEqual(self.svc['SupplementaryGroups'], 'audio')
        self.assertNotIn('DynamicUser', self.svc)      # RemoveIPC would tear down the shared dsnoop segment
        sysusers = (SERVICE / 'lumenos-wakeword.sysusers').read_text()
        self.assertIn('u lumenos-wakeword', sysusers)
        self.assertIn('m lumenos-wakeword audio', sysusers)

    def test_sandbox(self):
        expect = {'NoNewPrivileges': 'yes', 'ProtectSystem': 'strict', 'ProtectHome': 'yes', 'PrivateTmp': 'yes',
                  'CapabilityBoundingSet': '', 'RestrictNamespaces': 'yes', 'RestrictRealtime': 'yes',
                  'DevicePolicy': 'closed', 'DeviceAllow': 'char-alsa rw', 'SystemCallFilter': '@system-service',
                  'IPAddressDeny': 'any', 'IPAddressAllow': 'localhost', 'UMask': '0077',
                  'StateDirectoryMode': '0700'}
        for key, value in expect.items():
            with self.subTest(key=key):
                self.assertEqual(self.svc.get(key), value)
        self.assertNotIn('ReadWritePaths', self.svc)

    def test_protects_video(self):
        self.assertGreaterEqual(int(self.svc['Nice']), 10)
        self.assertLessEqual(int(self.svc['CPUQuota'].rstrip('%')), 50)
        self.assertLessEqual(int(self.svc['CPUWeight']), 50)

    def test_secrets_come_from_credentials(self):
        self.assertEqual(self.svc['ImportCredential'], 'lumenos-wakeword.*')
        self.assertNotIn('Environment', self.svc)

    def test_isolated_python_entrypoints(self):
        self.assertTrue(self.svc['ExecStart'].startswith('/usr/bin/python3 -I /opt/lumenos/wakeword/lumenos-wakeword'))
        self.assertIn('--check', self.svc['ExecStartPre'])

    def test_systemd_analyze_verify(self):
        tool = shutil.which('systemd-analyze')
        if not tool:
            self.skipTest('systemd-analyze not installed')
        result = subprocess.run([tool, 'verify', '--man=no', str(UNIT)], capture_output=True, text=True, timeout=60)
        own = [l for l in (result.stdout + result.stderr).splitlines() if 'lumenos-wakeword' in l
               and 'does not exist' not in l and 'Failed to resolve user' not in l]
        self.assertEqual(own, [])


class RegistryTests(unittest.TestCase):
    """services-spec.md §2, mirrored from service_policy.validate_entry (control branch)."""

    def test_entry(self):
        row = json.loads((REPO / 'services/lumenos-control/server/services/wakeword.json').read_text())
        self.assertEqual(set(row), {'schema', 'id', 'name', 'unit', 'description', 'uses', 'modes', 'default',
                                    'requires', 'conflicts', 'logs'})
        self.assertEqual(row['schema'], 1)
        self.assertRegex(row['id'], r'^[a-z][a-z0-9-]{0,31}$')
        self.assertEqual(row['id'], 'wakeword')
        self.assertEqual(row['unit'], UNIT.name)
        self.assertRegex(row['unit'], r'^lumenos-[a-z0-9][a-z0-9-]{0,63}\.service$')
        self.assertEqual(row['uses'], ['microphone', 'network'])
        self.assertEqual(row['modes'], ['automatic', 'manual', 'off'])
        self.assertEqual(row['default'], 'off')
        self.assertIs(row['logs'], False)
        self.assertEqual(row['requires'], ['wakeword-marker'])
        self.assertEqual(row['conflicts'], [])
        for key, limit in (('name', 80), ('description', 512)):
            self.assertTrue(0 < len(row[key]) <= limit and row[key].isprintable())

    def test_marker_matches_unit_condition(self):
        # The helper's marker for "wakeword-marker" must be the file the unit is gated on.
        self.assertIn('/etc/lumenos/sensors/enable-wakeword', UNIT.read_text())


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.prep = load_tool('prepare_wakeword', REPO / 'image/prepare-wakeword.py')
        self.lock = json.loads((SERVICE / 'models.lock.json').read_text())
        if not (WAKEWORD_ROOT / self.lock['wakeword_models']['hey_lumen']['onnx']['source']).is_file():
            self.skipTest('model sources not found under %s' % WAKEWORD_ROOT)
        if not HAVE_RUNTIME:
            self.skipTest('runtime wheel not found under %s' % WAKEWORD_RUNTIME)

    def test_stage_checks_hashes_and_ships_off(self):
        with tempfile.TemporaryDirectory() as d:
            receipt = self.prep.install(d, WAKEWORD_ROOT, runtime_wheels=WAKEWORD_RUNTIME)
            root = Path(d)
            self.assertEqual(receipt['state'], 'installed-off')
            self.assertFalse((root / 'etc/lumenos/wakeword.json').exists())
            self.assertFalse((root / 'etc/lumenos/sensors').exists())
            for name in ('hey_lumen.onnx', 'hey_lumen.tflite', 'melspectrogram.onnx', 'embedding_model.tflite'):
                self.assertTrue((root / 'opt/lumenos/wakeword/models' / name).is_file())
            # control owns the registry entry; the wakeword receipt must not claim it
            self.assertFalse((root / 'usr/share/lumenos/services/wakeword.json').exists())
            self.assertNotIn('usr/share/lumenos/services/wakeword.json', receipt['files'])
            self.assertTrue((root / 'opt/lumenos/wakeword/lumenos_wakeword/daemon.py').is_file())
            self.assertEqual((root / 'opt/lumenos/wakeword/lumenos-wakeword').stat().st_mode & 0o777, 0o755)

    def test_tampered_model_refused(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as root:
            for entry in self.prep.model_plan(self.lock, ('onnx', 'tflite')).values():
                target = Path(src) / entry['source']
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(WAKEWORD_ROOT / entry['source'], target)
            victim = Path(src) / self.lock['wakeword_models']['hey_lumen']['tflite']['source']
            data = bytearray(victim.read_bytes())
            data[100] ^= 0xff
            victim.write_bytes(bytes(data))
            with self.assertRaises(self.prep.PrepareError):
                self.prep.install(root, src, runtime_wheels=WAKEWORD_RUNTIME)


class PullSamplesTests(unittest.TestCase):
    def test_unpack_copies_only_reviewed_valid_clips(self):
        import io
        import tarfile
        import wave
        pull = load_tool('wakeword_pull', REPO / 'tools/wakeword-pull-samples.py')

        def wav(rate=16000, seconds=0.5):
            out = io.BytesIO()
            with wave.open(out, 'wb') as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(b'\0\0' * int(rate * seconds))
            return out.getvalue()
        members = {'positive/20261222T100000Z-pos-riley.wav': wav(),
                   'false_triggers/20261222T100001Z-trigger-612.wav': wav(),
                   'unreviewed/20261222T100002Z-trigger-700.wav': wav(),      # never copied
                   'positive/20261222T100003Z-pos-x.wav': wav(rate=8000),     # wrong format
                   'positive/../../evil.wav': wav()}
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode='w') as tar:
            for name, data in members.items():
                info = tarfile.TarInfo(name); info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        raw.seek(0)
        with tempfile.TemporaryDirectory() as d:
            counts, rejected = pull.unpack(raw, Path(d), 'mirror1', dry_run=False)
            self.assertEqual(counts, {'positive': 1, 'background': 0, 'false_triggers': 1})
            self.assertEqual(len(rejected), 3)
            self.assertTrue((Path(d) / 'positive/mirror1-20261222T100000Z-pos-riley.wav').is_file())
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ['false_triggers', 'positive'])


class RepoTests(unittest.TestCase):
    def test_no_model_or_audio_binaries_tracked(self):
        files = subprocess.run(['git', 'ls-files'], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
        # The reviewed demo media (lumenos-media/assets, every file licensed and hashed in its
        # manifest; chime.wav is the attributed CC-BY-3.0 freedesktop sound the wake word plays)
        # is not a wake-word recording.
        media = REPO / 'services/lumenos-media/assets'
        listed = set(json.loads((media / 'manifest.json').read_text())['files']) if (media / 'manifest.json').is_file() else set()
        bad = [f for f in files if re.search(r'\.(onnx|tflite|wav|npy)$', f) and ('wakeword' in f or 'lumen' in f)
               and not (f.startswith('services/lumenos-media/assets/') and f.rsplit('/', 1)[1] in listed)]
        self.assertEqual(bad, [])

    def test_lock_hashes_are_well_formed(self):
        lock = json.loads((SERVICE / 'models.lock.json').read_text())
        entries = [e[rt] for group in ('feature_models', 'wakeword_models') for e in lock[group].values() for rt in ('onnx', 'tflite')]
        self.assertEqual(len(entries), 10)
        for e in entries:
            self.assertRegex(e['sha256'], r'^[0-9a-f]{64}$')
            self.assertGreater(e['bytes'], 100000)


if __name__ == '__main__':
    unittest.main()
