"""Owner camera "Look in" wake feed consumer in lumenos-dim (root dimmer and lumenos-ui-state).

/run/lumenos-control/camera-view.json is read with the face Sleep feed's own reader: trusted
file and ancestors, current boot, producer-monotonic age 0..3000 ms, replay guard. Fresh and
"view": true puts the screen on at full; only the face Sleep off window beats it; anything
else is the same as no file. Regular files only: no backlight, camera or unit is touched.
"""
import datetime
import functools
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
FIX = REPO / 'tests/fixtures/face-sleep'
BOOT = '11111111-2222-4333-8444-555555555555'
GEN = 'a' * 32
MONO_MS = 100000


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


DIM = load('dim_camera_view', 'services/lumenos-dim/lumenos-dim.py')


def frame(**change):
    value = {'schema': 1, 'boot_id': BOOT, 'generation': GEN, 'seq': 1, 'mono_ms': MONO_MS,
             'valid_for_ms': 3000, 'view': True}
    value.update(change)
    return {k: v for k, v in value.items() if v is not ...}


class Feeds(unittest.TestCase):
    """trust_root is a private 0755 tree owned by this test user (production: '/', root/control)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'root'
        self.run = self.root / 'run/lumenos-control'
        self.run.mkdir(parents=True)
        for d in (self.root, self.root / 'run', self.run):
            os.chmod(d, 0o755)
        self.feed = self.run / 'camera-view.json'
        self.face = self.run / 'face-sleep.json'
        with patch.dict(os.environ, {}, clear=True):
            self.cfg = DIM.load_conf(str(REPO / 'services/lumenos-dim/dim.conf'))
        self.cfg.update(PRESENCE_FILE=str(self.root / 'presence'), SOURCE_HEARTBEAT_FILE=str(self.root / 'health'),
                        SETTINGS_FILE=str(self.root / 'settings.json'), MANUAL_WAKE_FILE=str(self.root / 'manual.json'),
                        AMBIENT_FILE=str(self.root / 'ambient-dark'), FACE_SLEEP_FILE=str(self.face),
                        CAMERA_VIEW_FILE=str(self.feed), FACE_SLEEP_OWNER='nobody-such-user')
        self.owners = frozenset({os.getuid()})
        self.tracker = DIM.FaceSleepTracker()
        self.face_tracker = DIM.FaceSleepTracker()
        self.now = datetime.datetime(2026, 12, 25, 23, 0).timestamp()
        self.local = datetime.datetime(2026, 12, 25, 23, 0)

    def write(self, value, path=None, mode=0o644):
        raw = value if isinstance(value, bytes) else (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode()
        path = path or self.feed
        tmp = path.with_name('.tmp')
        tmp.write_bytes(raw)
        os.chmod(tmp, mode)
        os.replace(tmp, path)

    def decide(self, mono_ms=MONO_MS, boot=BOOT, owners=None):
        return DIM.camera_view_decision(self.cfg, mono_ms / 1000, boot_id=boot, tracker=self.tracker,
                                        trust_root=str(self.root), owners=owners or self.owners)

    def presence(self, last_motion_ago, dark=False, mono_ms=MONO_MS):
        (self.root / 'presence').write_text(str(self.now - last_motion_ago))
        (self.root / 'health').write_text(str(mono_ms / 1000 - 0.5))
        (self.root / 'ambient-dark').write_text('1' if dark else '0')

    def state(self, mono_ms=MONO_MS):
        """display_state with both real readers pointed at the private trust root."""
        seam = dict(boot_id=BOOT, trust_root=str(self.root), owners=self.owners)
        with patch.object(DIM, 'camera_view_decision', functools.partial(DIM.camera_view_decision, tracker=self.tracker, **seam)), \
                patch.object(DIM, 'face_sleep_decision', functools.partial(DIM.face_sleep_decision, tracker=self.face_tracker, **seam)), \
                patch.object(DIM, '_boot_id', return_value=BOOT):
            return DIM.display_state(self.cfg, self.now, mono_ms / 1000, self.local)


class Reader(Feeds):
    def test_fresh_trusted_view(self):
        self.write(frame())
        self.assertEqual(self.decide(), {'view': True, 'status': 'fresh'})
        self.assertEqual(self.decide(MONO_MS + 3000), {'view': True, 'status': 'fresh'})

    def test_missing(self):
        self.assertEqual(self.decide(), {'view': False, 'status': 'missing'})

    def test_stale_or_from_the_future_is_ignored(self):
        self.write(frame())
        for mono in (MONO_MS + 3001, MONO_MS - 1):
            self.assertEqual(self.decide(mono), {'view': False, 'status': 'stale'}, mono)

    def test_repeated_file_never_extends_itself(self):
        self.write(frame())
        self.assertTrue(self.decide(MONO_MS + 2000)['view'])
        self.assertTrue(self.decide(MONO_MS + 3000)['view'])
        self.assertEqual(self.decide(MONO_MS + 3500), {'view': False, 'status': 'stale'})

    def test_other_boot_is_ignored(self):
        self.write(frame())
        self.assertEqual(self.decide(boot='99999999-2222-4333-8444-555555555555'), {'view': False, 'status': 'invalid'})

    def test_wrong_owner_or_mode_is_ignored(self):
        self.write(frame())
        self.assertEqual(self.decide(owners=frozenset({os.getuid() + 1})), {'view': False, 'status': 'invalid'})
        for mode in (0o664, 0o646, 0o666):
            self.write(frame(), mode=mode)
            self.assertEqual(self.decide(), {'view': False, 'status': 'invalid'}, oct(mode))

    def test_link_and_writable_ancestor_are_ignored(self):
        self.write(frame())
        os.link(self.feed, self.run / 'second')
        self.assertEqual(self.decide()['status'], 'invalid')
        (self.run / 'second').unlink()
        os.replace(self.feed, self.run / 'real.json')
        os.symlink('real.json', self.feed)
        self.assertEqual(self.decide()['status'], 'invalid')
        self.feed.unlink()
        self.write(frame())
        self.assertTrue(self.decide()['view'])
        os.chmod(self.root / 'run', 0o777)
        self.addCleanup(os.chmod, self.root / 'run', 0o755)
        self.assertEqual(self.decide(), {'view': False, 'status': 'invalid'})

    def test_regressing_seq_and_replay_are_ignored(self):
        self.write(frame(seq=5))
        self.assertTrue(self.decide()['view'])
        self.write(frame(seq=4))
        self.assertEqual(self.decide(), {'view': False, 'status': 'invalid'})
        self.write(frame(seq=5, mono_ms=MONO_MS - 1))                 # same seq, other bytes
        self.assertEqual(self.decide(), {'view': False, 'status': 'invalid'})
        self.write(frame(seq=6))
        self.assertTrue(self.decide()['view'])
        self.write(frame(seq=1, generation='b' * 32))                 # control restarted
        self.assertTrue(self.decide()['view'])
        self.write(frame(seq=7))                                      # the old process's file came back
        self.assertEqual(self.decide(), {'view': False, 'status': 'invalid'})

    def test_malformed_is_ignored(self):
        good = json.dumps(frame())
        face = json.loads((FIX / 'valid-motion-home.json').read_bytes())
        cases = {
            'not json': b'view\n', 'array': b'[true]\n', 'empty object': b'{}\n',
            'too big': b'{' + b' ' * 5000 + b'}', 'deep': b'[' * 2000,
            'duplicate key': ('{"view":true,' + good[1:]).encode(),
            'NaN': good.replace('100000', 'NaN').encode(),
            'extra key': frame(mode='full'), 'face frame only': face, 'face frame plus view': dict(face, view=True),
            'no seq': frame(seq=...), 'seq 0': frame(seq=0), 'seq bool': frame(seq=True), 'seq float': frame(seq=1.0),
            'mono float': frame(mono_ms=100000.0), 'mono negative': frame(mono_ms=-1),
            'valid_for other': frame(valid_for_ms=60000), 'schema 2': frame(schema=2),
            'boot shape': frame(boot_id='boot'), 'generation shape': frame(generation='A' * 32),
        }
        for name, value in cases.items():
            with self.subTest(name):
                self.tracker = DIM.FaceSleepTracker()
                self.write(value)
                self.assertEqual(self.decide(), {'view': False, 'status': 'invalid'})

    def test_view_must_be_exactly_true(self):
        for name, value in (('false', False), ('absent', ...), ('1', 1), ('string', 'true'), ('null', None)):
            with self.subTest(name):
                self.tracker = DIM.FaceSleepTracker()
                self.write(frame(view=value))
                self.assertEqual(self.decide(), {'view': False, 'status': 'invalid'})

    def test_own_replay_guard_separate_from_the_face_feed(self):
        self.assertIsNot(DIM._VIEW_TRACKER, DIM._FACE_TRACKER)
        self.assertEqual(self.cfg['CAMERA_VIEW_FILE'], str(self.feed))
        self.assertEqual(DIM.DEFAULTS['CAMERA_VIEW_FILE'], '/run/lumenos-control/camera-view.json')
        self.assertEqual(os.path.dirname(DIM.DEFAULTS['CAMERA_VIEW_FILE']), os.path.dirname(DIM.DEFAULTS['FACE_SLEEP_FILE']))


class Precedence(Feeds):
    def face_frame(self, name, **change):
        self.write(dict(json.loads((FIX / name).read_bytes()), **change), self.face)

    def test_view_wakes_an_idle_screen(self):
        self.presence(600)                                            # empty shop: idle off
        self.assertEqual(self.state()['mode'], 'off')
        self.write(frame())
        got = self.state()
        self.assertEqual((got['mode'], got['awake'], got['quiet'], got['quietReason']), ('full', True, False, None))
        self.assertEqual(got['cameraView'], {'view': True, 'status': 'fresh'})

    def test_view_beats_predim_dark_room_and_quiet_hours(self):
        self.presence(55)
        self.assertEqual(self.state()['mode'], 'predim')
        self.presence(1, dark=True)
        self.assertEqual(self.state()['mode'], 'quiet')
        (self.root / 'settings.json').write_text(json.dumps({'quietHours': {'enabled': True, 'start': '22:00', 'end': '06:00'}}))
        self.assertEqual(self.state()['mode'], 'off')
        self.write(frame())
        for ago, dark in ((55, False), (1, True), (600, True)):
            self.presence(ago, dark)
            got = self.state()
            self.assertEqual((got['mode'], got['awake'], got['quiet']), ('full', True, False), (ago, dark))

    def test_face_sleep_off_beats_the_view(self):
        self.presence(1)
        self.face_frame('valid-off.json')
        self.write(frame())
        got = self.state()
        self.assertEqual((got['mode'], got['awake'], got['quiet'], got['quietReason']), ('off', False, True, 'face-sleep'))
        self.assertEqual(got['cameraView'], {'view': True, 'status': 'fresh'})   # seen, and overruled
        self.assertEqual(got['faceSleep']['mode'], 'off')

    def test_face_pass_and_full_with_the_view_stay_full(self):
        self.presence(600)
        self.write(frame())
        for name in ('valid-pass.json', 'valid-motion-home.json'):
            self.face_tracker = DIM.FaceSleepTracker()
            self.face_frame(name)
            got = self.state()
            self.assertEqual((got['mode'], got['awake'], got['faceSleep']['status']), ('full', True, 'fresh'), name)

    def test_ignored_feeds_leave_idle_off(self):
        self.presence(600)
        cases = {'stale': (frame(mono_ms=MONO_MS - 3001), 'stale'), 'other boot': (frame(boot_id=BOOT.replace('1', '2')), 'invalid'),
                 'view false': (frame(view=False), 'invalid'), 'view absent': (frame(view=...), 'invalid'),
                 'malformed': (b'{"view":true}\n', 'invalid')}
        for name, (value, status) in cases.items():
            with self.subTest(name):
                self.tracker = DIM.FaceSleepTracker()
                self.write(value)
                got = self.state()
                self.assertEqual((got['mode'], got['awake'], got['cameraView']), ('off', False, {'view': False, 'status': status}))
        self.write(frame(), mode=0o666)
        self.assertEqual(self.state()['mode'], 'off')

    def test_feed_stops_and_idle_behaviour_resumes(self):
        seq = 0
        for tick in range(0, 5000, 500):                              # held: one write a second, dimmer polls at 500 ms
            if tick % 1000 == 0:
                seq += 1
                self.write(frame(seq=seq, mono_ms=MONO_MS + tick))
            self.presence(600 + tick / 1000, mono_ms=MONO_MS + tick)
            self.assertEqual(self.state(MONO_MS + tick)['mode'], 'full', tick)
        last = MONO_MS + 4000                                         # the writer stopped; file left in place
        self.presence(605, mono_ms=last + 3000)
        self.assertEqual(self.state(last + 3000)['mode'], 'full')
        for later in (3001, 3500, 60000):
            self.presence(605, mono_ms=last + later)
            got = self.state(last + later)
            self.assertEqual((got['mode'], got['awake'], got['cameraView']['status']), ('off', False, 'stale'), later)
        self.feed.unlink()                                            # or removed at once
        self.assertEqual(self.state(last + 60000)['cameraView'], {'view': False, 'status': 'missing'})
        self.presence(1, mono_ms=last + 60000)                        # and motion still works as before
        self.assertEqual(self.state(last + 60000)['mode'], 'full')

    def test_view_keeps_no_state_in_the_gate(self):
        """Root application seam: a view adds no Off wait and no hold of its own."""
        self.presence(600)
        self.write(frame())
        gate = DIM.FaceOffGate()
        self.assertEqual(gate.decide(self.state(), None, MONO_MS / 1000)['mode'], 'full')
        self.feed.unlink()
        self.assertEqual(gate.decide(self.state(), None, MONO_MS / 1000)['mode'], 'off')

    def test_face_feed_results_unchanged(self):
        self.presence(600)
        self.assertEqual(self.state()['faceSleep'], {'mode': 'pass', 'status': 'missing', 'why': None})
        self.face_frame('valid-off.json')
        got = self.state()['faceSleep']
        self.assertEqual(set(got), {'mode', 'status', 'why', 'frame', 'observed_ms'})
        self.assertEqual((got['mode'], got['status'], got['why'], got['observed_ms']), ('off', 'fresh', 'sleep', MONO_MS))
        self.assertEqual(self.state(MONO_MS + 3001)['faceSleep'], {'mode': 'pass', 'status': 'stale', 'why': None})

    def test_default_path_on_a_host_without_control_is_missing(self):
        cfg = dict(self.cfg, CAMERA_VIEW_FILE='/run/lumenos-control-absent-test/camera-view.json')
        self.assertEqual(DIM.camera_view_decision(cfg, 100), {'view': False, 'status': 'missing'})
        del cfg['CAMERA_VIEW_FILE']                                   # an older cfg dict still works
        self.assertIn(DIM.camera_view_decision(cfg, 100)['status'], ('missing', 'invalid', 'stale'))


if __name__ == '__main__':
    unittest.main()
