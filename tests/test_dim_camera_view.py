"""Owner camera "Look in" wake feed consumer in lumenos-dim (root dimmer and lumenos-ui-state).

/run/lumenos-control/camera-view.json is read with the face Sleep feed's own reader: trusted
file and ancestors, current boot, producer-monotonic age 0..3000 ms, replay guard. Fresh and
"view": true puts the screen on at full, inside the face Sleep off window too (the one "owner
wake", owner decision 2027-01-01); anything else is the same as no file, and when the feed stops
the Sleep window applies again. Regular files only: no backlight, camera or unit is touched.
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

    def test_face_pass_and_full_with_the_view_stay_full(self):
        self.presence(600)
        self.write(frame())
        for name in ('valid-pass.json', 'valid-motion-home.json'):
            self.face_tracker = DIM.FaceSleepTracker()
            self.face_frame(name)
            got = self.state()
            self.assertEqual((got['mode'], got['awake'], got['faceSleep']['status']), ('full', True, 'fresh'), name)
            self.assertIsNone(got['ownerWake'], 'outside the Sleep off window nothing is overridden')
            self.assertNotIn('ownerWake', got['faceSleep'])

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


def ui_record(state, **change):
    """What lumenos-ui-state publishes from one display_state (the released bridge copies faceSleep whole)."""
    return dict({'awake': state['awake'], 'backlightMode': state['mode'], 'policy_api': 2, 'policyStatus': 'shared-policy',
                 'boot_id': state['boot_id'], 'mono_ms': state['mono_ms'], 'faceSleep': state['faceSleep']}, **change)


class OwnerWake(Feeds):
    """The face Sleep off window: the owner's view lights the screen for as long as its feed is
    fresh, and nothing else does."""

    def asleep(self, mono_ms=MONO_MS, seq=1):
        self.write(dict(json.loads((FIX / 'valid-off.json').read_bytes()), mono_ms=mono_ms, seq=seq), self.face)

    def test_view_wakes_a_sleeping_screen_at_full_and_says_why(self):
        self.presence(600, dark=True)                                 # night: still, dark, and the legacy quiet hours too
        (self.root / 'settings.json').write_text(json.dumps({'quietHours': {'enabled': True, 'start': '22:00', 'end': '06:00'}}))
        self.asleep()
        got = self.state()
        self.assertEqual((got['mode'], got['awake'], got['quiet'], got['quietReason'], got['ownerWake']), ('off', False, True, 'face-sleep', None))
        self.assertEqual(set(got['faceSleep']), {'mode', 'status', 'why', 'frame', 'observed_ms'})
        self.write(frame())
        got = self.state()
        # Full, not the 5 % quiet level: the sign has to be readable.
        self.assertEqual((got['mode'], got['awake'], got['quiet'], got['quietReason']), ('full', True, False, None))
        self.assertEqual((got['ownerWake'], got['cameraView']), ('camera-view', {'view': True, 'status': 'fresh'}))
        # The Sleep frame is reported as it is (still off): the wake is named beside it, never by rewriting it.
        face = got['faceSleep']
        self.assertEqual((face['mode'], face['status'], face['why'], face['frame']['mode'], face['ownerWake']), ('off', 'fresh', 'sleep', 'off', 'camera-view'))
        self.assertIn(got['ownerWake'], DIM.OWNER_WAKE_REASONS)
        self.assertEqual(DIM.OWNER_WAKE_REASONS, frozenset({'camera-view'}), 'one owner wake reason, and no other user of it')

    def test_ignored_feeds_do_not_wake_a_sleeping_screen(self):
        self.presence(1)
        cases = {'stale': (frame(mono_ms=MONO_MS - 3001), 'stale'), 'from the future': (frame(mono_ms=MONO_MS + 1), 'stale'),
                 'other boot': (frame(boot_id=BOOT.replace('1', '2')), 'invalid'),
                 'view false': (frame(view=False), 'invalid'), 'view absent': (frame(view=...), 'invalid'),
                 'extra field': (frame(wake=True), 'invalid'), 'malformed': (b'{"view":true}\n', 'invalid')}
        for name, (value, status) in cases.items():
            with self.subTest(name):
                self.tracker, self.face_tracker = DIM.FaceSleepTracker(), DIM.FaceSleepTracker()
                self.asleep()
                self.write(value)
                got = self.state()
                self.assertEqual((got['mode'], got['awake'], got['quietReason'], got['ownerWake'], got['cameraView']),
                                 ('off', False, 'face-sleep', None, {'view': False, 'status': status}))
                self.assertNotIn('ownerWake', got['faceSleep'])
        self.tracker, self.face_tracker = DIM.FaceSleepTracker(), DIM.FaceSleepTracker()
        self.asleep()
        for mode, link in ((0o666, False), (0o644, True)):            # writable by others; a second link
            with self.subTest(mode=mode, link=link):
                self.write(frame(), mode=mode)
                if link:
                    os.link(self.feed, self.run / 'second-name')
                self.assertEqual(self.state()['mode'], 'off')
        (self.run / 'second-name').unlink()
        # A foreign writer: the file is not control's (or root's).
        seam = dict(boot_id=BOOT, trust_root=str(self.root))
        self.write(frame())
        with patch.object(DIM, 'camera_view_decision', functools.partial(DIM.camera_view_decision, tracker=DIM.FaceSleepTracker(), owners=frozenset({os.getuid() + 1}), **seam)), \
                patch.object(DIM, 'face_sleep_decision', functools.partial(DIM.face_sleep_decision, tracker=DIM.FaceSleepTracker(), owners=self.owners, **seam)), \
                patch.object(DIM, '_boot_id', return_value=BOOT):
            got = DIM.display_state(self.cfg, self.now, MONO_MS / 1000, self.local)
        self.assertEqual((got['mode'], got['ownerWake'], got['cameraView']['status']), ('off', None, 'invalid'))

    def test_replayed_or_regressing_feed_does_not_wake_a_sleeping_screen(self):
        self.presence(1)
        self.asleep()
        self.write(frame(seq=5))
        self.assertEqual(self.state()['mode'], 'full')
        self.feed.unlink()
        self.assertEqual(self.state()['mode'], 'off')
        for name, value in (('seq went back', frame(seq=4)), ('same seq, another body', frame(seq=5, mono_ms=MONO_MS - 1)),
                            ('retired generation', None)):
            with self.subTest(name):
                if value is None:
                    self.write(frame(generation='b' * 32))            # a newer control process...
                    self.assertEqual(self.state()['mode'], 'full')
                    value = frame(seq=9)                              # ...retires the old one for good
                self.write(value)
                got = self.state()
                self.assertEqual((got['mode'], got['ownerWake'], got['cameraView']['status']), ('off', None, 'invalid'))
        # The same bytes put back later cannot extend themselves either: age is the producer's clock.
        self.write(frame(generation='b' * 32))
        self.asleep(MONO_MS + 3001, seq=2)
        got = self.state(MONO_MS + 3001)
        self.assertEqual((got['mode'], got['cameraView']['status']), ('off', 'stale'))

    def test_the_wake_never_outlives_the_feed_and_sleep_resumes_by_itself(self):
        """One write a second while held, then the writer stops (view over, or control died with the
        file left behind): off again no later than 3 s after the last write, with no state kept."""
        self.presence(1)                                              # someone is moving: still Sleep
        seq = 0
        for tick in range(0, 5000, 500):
            if tick % 1000 == 0:
                seq += 1
                self.write(frame(seq=seq, mono_ms=MONO_MS + tick))
                self.asleep(MONO_MS + tick, seq)
            self.presence(1, mono_ms=MONO_MS + tick)
            got = self.state(MONO_MS + tick)
            self.assertEqual((got['mode'], got['ownerWake']), ('full', 'camera-view'), tick)
        last = MONO_MS + 4000
        for later in (3000, 3001, 3500, 60000):
            self.asleep(last + later, seq + later)
            self.presence(1, mono_ms=last + later)
            got = self.state(last + later)
            want = ('full', True, 'camera-view', 'fresh') if later == 3000 else ('off', False, None, 'stale')
            self.assertEqual((got['mode'], got['awake'], got['ownerWake'], got['cameraView']['status']), want, later)
            self.assertEqual(got['faceSleep']['mode'], 'off')
        self.feed.unlink()                                            # removed at once, as every end of a view does
        got = self.state(last + 60000)
        self.assertEqual((got['mode'], got['quietReason'], got['ownerWake'], got['cameraView']), ('off', 'face-sleep', None, {'view': False, 'status': 'missing'}))

    def test_nothing_else_wakes_a_sleeping_screen(self):
        """Motion, a lit room, a manual wake and the absence of any feed: the Sleep window is as it was."""
        self.asleep()
        (self.root / 'manual.json').write_text(json.dumps({'ts': self.now, 'until': self.now + 600}))
        for ago, dark in ((0, False), (1, True), (600, False)):
            self.presence(ago, dark)
            got = self.state()
            self.assertEqual((got['mode'], got['awake'], got['quiet'], got['quietReason'], got['ownerWake']), ('off', False, True, 'face-sleep', None), (ago, dark))
            self.assertNotIn('ownerWake', got['faceSleep'])

    def test_root_gate_lights_at_once_and_waits_for_the_ui_before_off_again(self):
        """backlight_state's application guard: an owner wake is applied immediately, even when Off
        had long been confirmed; afterwards Off needs the UI to observe Off again and the grace."""
        self.presence(1)
        gate = DIM.FaceOffGate()

        def step(ms, view, ui_of=None):
            self.asleep(ms, ms)
            if view:
                self.write(frame(seq=ms, mono_ms=ms))
            elif self.feed.exists():
                self.feed.unlink()
            state = self.state(ms)
            ui = ui_record(self.state(ms) if ui_of is None else ui_of)
            return gate.decide(state, ui, ms / 1000), state
        t = MONO_MS
        for ms in range(t, t + 10000, 1000):                          # asleep for a while: Off confirmed after 9 s
            got, _ = step(ms, False)
        self.assertEqual((got['mode'], got['faceOffStatus']), ('off', 'confirmed'))
        t += 10000
        asleep_ui = self.state(t - 1000)
        got, woke = step(t, True, ui_of=asleep_ui)                    # the feed appears; the UI bridge has not seen it yet
        self.assertEqual((got['mode'], got['awake'], got['faceOffStatus']), ('full', True, 'owner-wake'))
        self.assertIsNone(gate.since)
        for ms in range(t + 1000, t + 5000, 1000):
            got, woke = step(ms, True)
            self.assertEqual((got['mode'], got['faceOffStatus']), ('full', 'owner-wake'))
        t += 5000
        got, _ = step(t, False, ui_of=woke)                           # view over; the UI bridge still shows the wake
        self.assertEqual((got['mode'], got['faceOffStatus']), ('full', 'waiting-for-ui'))
        modes = [step(ms, False)[0]['mode'] for ms in range(t + 1000, t + 12000, 1000)]
        self.assertEqual(modes, ['full'] * 9 + ['off'] * 2, 'Off again after the 9 s the UI must observe it, and it stays off')

    def test_a_frozen_ui_record_of_the_wake_is_not_an_owner_wake(self):
        """display_state is the decision: once the feed is gone it says off. A UI bridge frozen
        on the wake record is the gate's ordinary lost-Off-evidence case (lit, as before this
        change), never an owner wake, and its record stops being evidence after 5 s."""
        self.presence(1)
        self.asleep()
        self.write(frame())
        woke = self.state()
        self.feed.unlink()
        gate = DIM.FaceOffGate()
        for ms in range(MONO_MS + 1000, MONO_MS + 20000, 1000):
            self.asleep(ms, ms)
            state = self.state(ms)
            self.assertEqual((state['mode'], state['ownerWake']), ('off', None))
            got = gate.decide(state, ui_record(woke), ms / 1000)      # the bridge froze on the wake record
            self.assertEqual(got['mode'], 'full')                     # fail-bright, as for any lost Off evidence...
            self.assertEqual(got['faceOffStatus'], 'waiting-for-ui')  # ...and never called an owner wake
        self.assertIsNone(DIM.face_replica(ui_record(woke), (MONO_MS + 5001) / 1000, BOOT), 'a frozen record is not evidence after 5 s')


if __name__ == '__main__':
    unittest.main()
