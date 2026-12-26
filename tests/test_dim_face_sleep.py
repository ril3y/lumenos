"""Face Sleep time power feed consumer in lumenos-dim (shared by the root dimmer and lumenos-ui-state).

Replays the shared schema-1 vectors (tests/fixtures/face-sleep, SHA manifest) and checks trusted-file
reads, boot/monotonic freshness, replay refusal and precedence over the legacy policy. Regular files
only: no backlight, camera or unit is touched.
"""
import datetime
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
FIX = REPO / 'tests/fixtures/face-sleep'
BOOT = '11111111-2222-4333-8444-555555555555'
MONO_MS = 100000


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


DIM = load('dim_face_sleep', 'services/lumenos-dim/lumenos-dim.py')


def vectors(prefix):
    return sorted(p for p in FIX.glob(prefix + '-*.json'))


class SharedVectors(unittest.TestCase):
    def test_manifest_covers_every_vector_byte_for_byte(self):
        listed = {}
        for line in (FIX / 'MANIFEST.sha256').read_text().splitlines():
            digest, name = line.split()
            listed[name.lstrip('*')] = digest
        files = {p.name for p in FIX.glob('*.json')}
        self.assertEqual(set(listed), files)
        for name, digest in listed.items():
            self.assertEqual(hashlib.sha256((FIX / name).read_bytes()).hexdigest(), digest, name)
        self.assertEqual((len(vectors('valid')), len(vectors('invalid'))), (5, 18))

    def test_valid_vectors_accepted(self):
        for path in vectors('valid'):
            self.assertTrue(DIM.face_sleep_valid(json.loads(path.read_bytes())), path.name)

    def test_invalid_vectors_refused(self):
        for path in vectors('invalid'):
            self.assertFalse(DIM.face_sleep_valid(json.loads(path.read_bytes())), path.name)


class Consumer(unittest.TestCase):
    """trust_root is a private 0755 directory owned by this test user (production: '/', root/control)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'root'
        (self.root / 'run/lumenos-control').mkdir(parents=True)
        for d in (self.root, self.root / 'run', self.root / 'run/lumenos-control'):
            os.chmod(d, 0o755)
        self.feed = self.root / 'run/lumenos-control/face-sleep.json'
        self.cfg = {'FACE_SLEEP_FILE': str(self.feed), 'FACE_SLEEP_OWNER': 'nobody-such-user'}
        self.owners = frozenset({os.getuid()})
        self.tracker = DIM.FaceSleepTracker()

    def write(self, value, mode=0o644):
        raw = (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode() if not isinstance(value, bytes) else value
        tmp = self.feed.with_name('.tmp')
        tmp.write_bytes(raw)
        os.chmod(tmp, mode)
        os.replace(tmp, self.feed)

    def decide(self, mono_ms=MONO_MS, boot=BOOT):
        return DIM.face_sleep_decision(self.cfg, mono_ms / 1000, boot_id=boot, tracker=self.tracker,
                                       trust_root=str(self.root), owners=self.owners)

    def fixture(self, name, **change):
        return dict(json.loads((FIX / name).read_bytes()), **change)

    def test_fresh_off_full_pass(self):
        for name, mode in (('valid-off.json', 'off'), ('valid-motion-home.json', 'full'), ('valid-pass.json', 'pass')):
            self.tracker = DIM.FaceSleepTracker()
            self.write(self.fixture(name))
            got = self.decide()
            self.assertEqual((got['status'], got['mode']), ('fresh', mode), name)

    def test_missing_is_pass(self):
        self.assertEqual(self.decide(), {'mode': 'pass', 'status': 'missing', 'why': None})

    def test_freshness_window_is_producer_monotonic_0_to_3000(self):
        self.write(self.fixture('valid-off.json'))
        self.assertEqual(self.decide(MONO_MS + 3000)['mode'], 'off')
        for mono in (MONO_MS + 3001, MONO_MS - 1):
            self.tracker = DIM.FaceSleepTracker()
            got = self.decide(mono)
            self.assertEqual((got['status'], got['mode']), ('stale', 'pass'), mono)

    def test_repeated_file_never_extends_itself(self):
        self.write(self.fixture('valid-off.json'))
        self.assertEqual(self.decide(MONO_MS + 1000)['mode'], 'off')
        self.assertEqual(self.decide(MONO_MS + 2000)['mode'], 'off')     # same seq, same bytes: still its own stamp
        self.assertEqual(self.decide(MONO_MS + 3500)['status'], 'stale')

    def test_other_boot_refused(self):
        self.write(self.fixture('valid-off.json'))
        self.assertEqual(self.decide(boot='99999999-2222-4333-8444-555555555555')['status'], 'invalid')

    def test_backwards_seq_and_changed_body_same_seq_refused(self):
        self.write(self.fixture('valid-off.json', seq=5))
        self.assertEqual(self.decide()['mode'], 'off')
        self.write(self.fixture('valid-off.json', seq=4))
        self.assertEqual(self.decide()['status'], 'invalid')
        self.write(self.fixture('valid-motion-home.json', seq=5))
        self.assertEqual(self.decide()['status'], 'invalid')
        self.write(self.fixture('valid-motion-home.json', seq=6))
        self.assertEqual(self.decide()['mode'], 'full')

    def test_new_generation_resets_seq_and_retires_the_old_one(self):
        self.write(self.fixture('valid-off.json', seq=9))
        self.assertEqual(self.decide()['mode'], 'off')
        self.write(self.fixture('valid-off.json', seq=1, generation='b' * 32))
        self.assertEqual(self.decide()['mode'], 'off')
        self.write(self.fixture('valid-off.json', seq=10))       # old generation came back
        self.assertEqual(self.decide()['status'], 'invalid')

    def test_untrusted_files_refused(self):
        cases = {
            'group-writable file': lambda: self.write(self.fixture('valid-off.json'), mode=0o664),
            'symlink': lambda: (self.write(self.fixture('valid-off.json')),
                                os.replace(self.feed, self.feed.with_name('real.json')),
                                os.symlink('real.json', self.feed)),
            'hard link': lambda: (self.write(self.fixture('valid-off.json')), os.link(self.feed, self.feed.with_name('second'))),
            'too big': lambda: self.write(b'{' + b' ' * 5000 + b'}'),
            'duplicate key': lambda: self.write(b'{"mode":"off",' + json.dumps(self.fixture('valid-off.json'))[1:].encode()),
            'NaN': lambda: self.write(json.dumps(self.fixture('valid-off.json')).replace('100000', 'NaN').encode()),
            'not json': lambda: self.write(b'off\n'),
        }
        for name, make in cases.items():
            with self.subTest(name):
                for p in self.feed.parent.iterdir():
                    p.unlink()
                self.tracker = DIM.FaceSleepTracker()
                make()
                got = self.decide()
                self.assertEqual((got['status'], got['mode']), ('invalid', 'pass'), name)

    def test_writable_ancestor_refused(self):
        self.write(self.fixture('valid-off.json'))
        os.chmod(self.root / 'run', 0o777)
        self.addCleanup(os.chmod, self.root / 'run', 0o755)
        self.assertEqual(self.decide()['status'], 'invalid')

    def test_foreign_owner_refused(self):
        self.write(self.fixture('valid-off.json'))
        got = DIM.face_sleep_decision(self.cfg, MONO_MS / 1000, boot_id=BOOT, tracker=self.tracker,
                                      trust_root=str(self.root), owners=frozenset({0}) - {os.getuid()} or frozenset({-1}))
        self.assertEqual(got['status'], 'invalid')


class Precedence(unittest.TestCase):
    """display_state: an active face window wins; pass/missing/stale leave the legacy policy unchanged."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        with patch.dict(os.environ, {}, clear=True):
            self.cfg = DIM.load_conf(str(REPO / 'services/lumenos-dim/dim.conf'))
        self.cfg.update(PRESENCE_FILE=str(root / 'presence'), SOURCE_HEARTBEAT_FILE=str(root / 'health'),
                        SETTINGS_FILE=str(root / 'settings.json'), MANUAL_WAKE_FILE=str(root / 'manual.json'),
                        AMBIENT_FILE=str(root / 'ambient-dark'), FACE_SLEEP_FILE=str(root / 'none.json'))
        self.root = root
        self.now = datetime.datetime(2026, 12, 25, 23, 0).timestamp()
        self.local = datetime.datetime(2026, 12, 25, 23, 0)

    def fresh_presence(self, last_motion_ago, dark=False):
        (self.root / 'presence').write_text(str(self.now - last_motion_ago))
        (self.root / 'health').write_text('99.5')
        (self.root / 'ambient-dark').write_text('1' if dark else '0')

    def state(self, face):
        with patch.object(DIM, 'face_sleep_decision', return_value=face):
            return DIM.display_state(self.cfg, self.now, 100, self.local)

    def test_face_off_beats_dark_quiet_and_motion(self):
        self.fresh_presence(1, dark=True)                                    # someone just moved, dark room
        legacy = self.state({'mode': 'pass', 'status': 'missing', 'why': None})
        self.assertEqual((legacy['mode'], legacy['quietReason']), ('quiet', 'dark'))
        got = self.state({'mode': 'off', 'status': 'fresh', 'why': 'sleep'})
        self.assertEqual((got['mode'], got['awake'], got['quiet'], got['quietReason']), ('off', False, True, 'face-sleep'))

    def test_face_off_beats_quiet_hours_night_clock_and_dead_feeder(self):
        (self.root / 'settings.json').write_text(json.dumps({'quietHours': {'enabled': True, 'start': '22:00', 'end': '06:00', 'nightClock': True}}))
        self.assertEqual(self.state({'mode': 'pass', 'status': 'missing', 'why': None})['mode'], 'quiet')
        self.assertEqual(self.state({'mode': 'off', 'status': 'fresh', 'why': 'sleep'})['mode'], 'off')

    def test_face_motion_wake_is_full_even_in_a_dark_room(self):
        self.fresh_presence(1, dark=True)
        got = self.state({'mode': 'full', 'status': 'fresh', 'why': 'motion'})
        self.assertEqual((got['mode'], got['awake'], got['quiet']), ('full', True, False))

    def test_pass_and_stale_leave_legacy_idle_off_untouched(self):
        self.fresh_presence(600)                                             # 10 min still: legacy idle off
        for face in ({'mode': 'pass', 'status': 'fresh', 'why': 'home'}, {'mode': 'pass', 'status': 'stale', 'why': None}):
            self.assertEqual(self.state(face)['mode'], 'off')

    def test_missing_feed_file_end_to_end_is_pass(self):
        # Real trust root '/': a control runtime directory that does not exist (control not running).
        self.cfg['FACE_SLEEP_FILE'] = '/run/lumenos-control-absent-test/face-sleep.json'
        self.fresh_presence(1)
        got = DIM.display_state(self.cfg, self.now, 100, self.local)
        self.assertEqual((got['mode'], got['faceSleep']['status']), ('full', 'missing'))


if __name__ == '__main__':
    unittest.main()
