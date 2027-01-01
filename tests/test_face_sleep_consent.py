"""Paired dim/UI/control consent faults; mock files only, never hardware or capture."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


D = load('consent_dim', 'services/lumenos-dim/lumenos-dim.py')
U = load('consent_ui', 'ui/lumenos-ui/lumenos-ui-state.py')
I = load('consent_indicator', 'services/lumenos-control/server/indicator.py')
FRAME = json.loads((ROOT / 'tests/fixtures/face-sleep/valid-off.json').read_bytes())
BOOT = FRAME['boot_id']


def record(mode='off', mono=100, generation=None, seq=1):
    frame = dict(FRAME, generation=generation or FRAME['generation'], seq=seq,
                 mono_ms=int(mono * 1000))
    if mode == 'pass':
        frame.update(active=False, asleep=False, mode='pass', why='home')
    elif mode == 'full':
        frame.update(active=True, asleep=False, mode='full', why='motion', wake='motion')
    return {'awake': mode != 'off', 'backlightMode': 'off' if mode == 'off' else 'full',
            'policy_api': 2, 'policyStatus': 'shared-policy', 'boot_id': BOOT,
            'mono_ms': int(mono * 1000), 'ts': 1000,
            'faceSleep': {'status': 'fresh', 'mode': mode, 'why': frame['why'], 'frame': frame}}


class Consent(unittest.TestCase):
    def test_old_cached_policy_is_not_positive_microphone_consent(self):
        old = {'awake': True, 'backlightMode': 'full', 'policyStatus': 'shared-policy',
               'policy_api': 1, 'ts': 1000}
        self.assertFalse(I.known_awake(old, 1000))

    def test_invalid_face_input_stays_visually_awake_but_never_consent_qualified(self):
        with patch.object(D, '_trusted_feed_bytes', side_effect=PermissionError), \
                patch.object(D, '_boot_id', return_value=BOOT), \
                patch.object(U, 'read_json', return_value=None):
            state = U.compute(1000, 100, policy=D, config=D.DEFAULTS)
        self.assertTrue(state['awake'])
        self.assertEqual(state['faceSleep']['status'], 'invalid')
        self.assertFalse(I.known_awake(state, 1000))
        # The root reader still sees a fresh Off frame, but the UI principal cannot.
        # Exercise the actual application seam with the UI's fallback record.
        def root_intent(*args):
            return {'mode': 'off', 'awake': False, 'quiet': True, 'quietReason': 'face-sleep',
                    'boot_id': BOOT, 'faceSleep': record()['faceSleep']}
        with patch.object(D, 'display_state', side_effect=root_intent), \
                patch.object(D, 'read_ui_replica', return_value=state):
            gate = D.FaceOffGate()
            self.assertEqual(D.backlight_state(D.DEFAULTS, gate=gate, now=1000, monotonic=100)['mode'], 'full')
            self.assertIsNone(gate.since)

    def test_control_requires_boot_monotonic_and_fresh_valid_frame(self):
        good = record('pass')
        self.assertTrue(I.known_awake(good, 1000, monotonic=100, boot_id=BOOT))
        self.assertTrue(I.known_awake(record('full'), 1000, monotonic=100, boot_id=BOOT))
        changes = [({'policy_api': 1}), ({'policy_api': True}), ({'mono_ms': 96999}),
                   ({'mono_ms': 100001}), ({'mono_ms': True}), ({'boot_id': 'old-boot'}),
                   ({'faceSleep': None}), ({'faceSleep': {'status': 'missing'}})]
        for fields in changes:
            with self.subTest(fields=fields):
                self.assertFalse(I.known_awake(dict(good, **fields), 1000, monotonic=100, boot_id=BOOT))
        for fields in ({'boot_id': 'old-boot'}, {'mono_ms': 96999}, {'seq': True}, {'mode': 'off'}):
            bad = copy.deepcopy(good)
            bad['faceSleep']['frame'].update(fields)
            self.assertFalse(I.known_awake(bad, 1000, monotonic=100, boot_id=BOOT))
        for status in ('stale', 'missing', 'invalid'):
            bad = copy.deepcopy(good)
            bad['faceSleep']['status'] = status
            self.assertFalse(I.known_awake(bad, 1000, monotonic=100, boot_id=BOOT))

    def test_owner_wake_is_awake_only_for_the_caller_that_asks_and_only_from_the_policy_record(self):
        """Face Sleep off + the shared policy's own word that it lit the panel for an owner wake.
        Microphone consent (the default call) stays False; every other gate stays in force."""
        woken = record('off')
        woken.update(awake=True, backlightMode='full')
        woken['faceSleep']['ownerWake'] = 'camera-view'
        ask = lambda value, **kw: I.known_awake(value, 1000, monotonic=100, boot_id=BOOT, **kw)
        self.assertTrue(ask(woken, owner_wake=True))
        self.assertFalse(ask(woken), 'an owner wake is not microphone consent')
        self.assertFalse(ask(woken, owner_wake=False))
        self.assertFalse(ask(woken, owner_wake=1), 'the flag is exactly True')
        self.assertFalse(ask(record('off'), owner_wake=True), 'plain Sleep is asleep for everyone')
        for fields in ({'awake': False}, {'backlightMode': 'off'}, {'backlightMode': 'quiet'}, {'backlightMode': 'predim'}, {'policy_api': 1},
                       {'policyStatus': 'unavailable'}, {'mono_ms': 94999}, {'boot_id': 'old-boot'}, {'ts': 989}):
            with self.subTest(fields=fields):
                self.assertFalse(ask(dict(woken, **fields), owner_wake=True))
        for value in (None, True, 1, '', 'alert', 'Camera-View', ['camera-view'], {'camera-view': True}):
            with self.subTest(ownerWake=value):
                bad = copy.deepcopy(woken)
                bad['faceSleep']['ownerWake'] = value
                self.assertFalse(ask(bad, owner_wake=True))
        bad = copy.deepcopy(woken)
        del bad['faceSleep']['ownerWake']
        self.assertFalse(ask(dict(bad, ownerWake='camera-view'), owner_wake=True), 'only the word inside the copied policy object counts')
        for fields in ({'mono_ms': 96999}, {'boot_id': 'old-boot'}, {'seq': True}):
            bad = copy.deepcopy(woken)
            bad['faceSleep']['frame'].update(fields)
            self.assertFalse(ask(bad, owner_wake=True))
        for status in ('stale', 'missing', 'invalid'):
            bad = copy.deepcopy(woken)
            bad['faceSleep']['status'] = status
            self.assertFalse(ask(bad, owner_wake=True))
        # Awake hours: the flag changes nothing.
        for mode in ('pass', 'full'):
            self.assertTrue(ask(record(mode), owner_wake=True))
            self.assertTrue(ask(record(mode)))

    def test_display_state_reader_gives_both_answers_from_one_read(self):
        woken = record('off')
        woken.update(awake=True, backlightMode='full')
        woken['faceSleep']['ownerWake'] = 'camera-view'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            clock = [100.0]
            state = I.DisplayState(path, owners={os.getuid()}, clock=lambda: clock[0], utc=lambda: 1000)

            def put(value):
                path.write_text(json.dumps(dict(value, ts=1000 + clock[0] / 1000, mono_ms=int(clock[0] * 1000),
                                                faceSleep=dict(value['faceSleep'], frame=dict(value['faceSleep']['frame'], mono_ms=int(clock[0] * 1000))))))
                os.chmod(path, 0o644)
            with patch.object(I.Path, 'read_text', return_value=BOOT):
                self.assertEqual((state(), state.owner_wake()), (False, False))      # no record
                clock[0] += 1
                put(woken)
                self.assertEqual((state(), state.owner_wake()), (False, True))
                clock[0] += 1
                put(record('off'))                                                 # the wake is over: plain Sleep
                self.assertEqual((state(), state.owner_wake()), (False, False))
                clock[0] += 1
                put(record('pass'))
                self.assertEqual((state(), state.owner_wake()), (True, True))
                clock[0] += 1
                put(woken)
                self.assertEqual((state(), state.owner_wake()), (False, True))
                clock[0] += 5.001                                                  # the bridge froze on the wake record
                self.assertEqual((state(), state.owner_wake()), (False, False))

    def test_indicator_lit_uses_the_owner_wake_reader_only_when_asked(self):
        class Reader:
            def __call__(self):
                return False

            def owner_wake(self):
                return True
        indicator = I.Indicator(awake=Reader(), generation='a' * 32, boot=BOOT)
        self.assertEqual((indicator.lit(), indicator.lit(False), indicator.lit(True)), (False, False, True))
        card = {'publisher': 'platform_camera', 'id': 'viewing', 'revision': 1, 'generation': 'a' * 32, 'state': 'shown'}
        indicator.acknowledge(0, 0, 'cleared', 'cleared', card)
        seen = lambda **kw: indicator.card_visible('platform_camera', 'viewing', 1, 'a' * 32, **kw)
        self.assertEqual((seen(), seen(owner_wake=True)), (False, True))
        self.assertFalse(indicator.indicator_visible())
        with self.assertRaises(I.IndicatorError):                                   # no microphone lease from an owner wake
            __import__('asyncio').run(indicator.lease('mic-listening', 4))
        plain = I.Indicator(awake=lambda: False, generation='a' * 32, boot=BOOT)       # an awake without the reader: the plain rule
        self.assertFalse(plain.lit(True))

    def test_ui_rejects_old_cached_module_even_when_it_says_awake(self):
        class Old:
            POLICY_API = 1

            @staticmethod
            def display_state(*args):
                return {'awake': True, 'mode': 'full', 'status': 'fresh', 'presenceAge': 0,
                        'quiet': False}

        state = U.compute(1000, 100, policy=Old(), config={})
        self.assertTrue(state['awake'])
        self.assertEqual(state['policyStatus'], 'unavailable')
        self.assertFalse(I.known_awake(state, 1000))


class OffGate(unittest.TestCase):
    def intent(self, mono=100, generation=None):
        ui = record(mono=mono, generation=generation)
        return {'mode': 'off', 'awake': False, 'quiet': True, 'quietReason': 'face-sleep',
                'faceSleep': ui['faceSleep'], 'boot_id': BOOT}

    def test_missing_invalid_stale_old_or_awake_replica_cannot_power_off(self):
        good = record()
        bad_values = [None, {}, dict(good, policy_api=1), dict(good, awake=True),
                      dict(good, mono_ms=96999), dict(good, boot_id='old-boot'),
                      dict(good, backlightMode='full'), dict(good, faceSleep={'status': 'invalid'})]
        for bad in bad_values:
            with self.subTest(bad=bad):
                gate = D.FaceOffGate()
                self.assertEqual(gate.decide(self.intent(), bad, 100)['mode'], 'full')
                self.assertEqual(gate.decide(self.intent(110), bad, 110)['mode'], 'full')

    def test_continuous_matching_off_evidence_waits_for_capture_stop_grace(self):
        gate = D.FaceOffGate()
        self.assertEqual(gate.decide(self.intent(), record(), 100)['mode'], 'full')
        # New samples/seq advance rather than replaying an expired record.
        for mono in (102, 104, 106, 108.999):
            self.assertEqual(gate.decide(self.intent(mono), record(mono=mono), mono)['mode'], 'full')
        self.assertEqual(gate.decide(self.intent(109), record(mono=109), 109)['mode'], 'off')
        # Any lost evidence immediately restores light and restarts the grace.
        self.assertEqual(gate.decide(self.intent(110), None, 110)['mode'], 'full')
        self.assertEqual(gate.decide(self.intent(111), record(mono=111), 111)['mode'], 'full')

    def test_wrong_generation_future_ack_or_sequence_is_refused(self):
        for fields in ({'generation': 'f' * 32}, {'seq': 2}, {'mono_ms': 100001}):
            ui = record()
            ui['faceSleep']['frame'].update(fields)
            gate = D.FaceOffGate()
            self.assertEqual(gate.decide(self.intent(), ui, 100)['mode'], 'full')
            self.assertIsNone(gate.since)

    def test_old_off_ack_must_not_dim_a_motion_wake_or_legacy_pass(self):
        gate = D.FaceOffGate()
        gate.decide(self.intent(), record(), 100)
        for mode in ('full', 'quiet', 'off'):
            intent = {'mode': mode, 'awake': mode != 'off', 'faceSleep': {'mode': 'pass'}}
            self.assertEqual(gate.decide(intent, record(), 106)['mode'], mode)
        self.assertIsNone(gate.since)

    def test_real_main_guards_startup_then_off_then_restores_on_replica_loss(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, value in (('max_brightness', '100'), ('brightness', '37'), ('bl_power', '0')):
                (root / name).write_text(value)
            cfg = dict(D.DEFAULTS, BACKLIGHT_PATH=folder, RAMP_MS='0')
            mono, samples = [100.0], []

            def sleep(seconds):
                if seconds == 0:
                    return
                samples.append((mono[0], (root / 'brightness').read_text(), (root / 'bl_power').read_text()))
                mono[0] += seconds
                if mono[0] >= 111:
                    raise KeyboardInterrupt

            with patch.object(D, 'load_conf', return_value=cfg), \
                    patch.object(D, 'display_state', side_effect=lambda *a: self.intent(mono[0])), \
                    patch.object(D, 'read_ui_replica', side_effect=lambda *a: record(mono=mono[0]) if mono[0] < 110 else None), \
                    patch.object(D.time, 'monotonic', side_effect=lambda: mono[0]), \
                    patch.object(D.time, 'sleep', side_effect=sleep), \
                    patch.object(D.signal, 'signal'), patch('sys.argv', ['dim']), self.assertRaises(KeyboardInterrupt):
                D.main()
            self.assertTrue(all((brightness, power) == ('100', '0') for mono, brightness, power in samples if mono < 109))
            self.assertIn((109.0, '0', '4'), samples)
            self.assertIn((110.0, '100', '0'), samples)

    def test_grace_covers_the_adapter_and_capture_budgets(self):
        self.assertGreaterEqual(D.FACE_OFF_GRACE_S, I.AWAKE_CACHE_S + I.SWEEP_S + I.LEASE_GRANT_S + I.CAPTURE_STOP_GRACE_S)


class TrustedReads(unittest.TestCase):
    def test_same_size_mutation_during_read_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            root.chmod(0o755)
            feed = root / 'feed'
            raw = json.dumps(FRAME).encode()
            feed.write_bytes(raw)
            feed.chmod(0o644)
            real_read = os.read

            def change(fd, size):
                body = real_read(fd, size)
                feed.write_bytes(b' ' * len(raw))
                stat = feed.stat()
                os.utime(feed, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1000000000))
                return body

            with patch.object(D.os, 'read', side_effect=change), self.assertRaises(ValueError):
                D._trusted_feed_bytes(str(feed), str(root), {os.getuid()})


class ObservationCadence(unittest.TestCase):
    def test_frame_age_is_measured_at_ui_observation_then_observation_at_reader(self):
        value = record('pass')
        value['faceSleep']['frame']['mono_ms'] = 97000
        self.assertTrue(I.known_awake(value, 1005, monotonic=105, boot_id=BOOT))
        self.assertIsNotNone(D.face_replica(value, 105, BOOT))
        self.assertFalse(I.known_awake(value, 1005.001, monotonic=105.001, boot_id=BOOT))
        self.assertIsNone(D.face_replica(value, 105.001, BOOT))
        for bad_frame_ms in (96999, 100001):
            value['faceSleep']['frame']['mono_ms'] = bad_frame_ms
            self.assertFalse(I.known_awake(value, 1000, monotonic=100, boot_id=BOOT))
            self.assertIsNone(D.face_replica(value, 100, BOOT))

    def test_hour_of_nonzero_compute_has_no_night_relights_or_awake_consent_drops(self):
        # Producer period 1.002s, UI sleeps 2s AFTER compute, root polls every .5s.
        # Source timestamps stay immutable; publication/observation are separate events.
        base = 100000
        for compute_ms in (20, 50, 150):
            gate, latest, next_start, off_at, relights, drops = D.FaceOffGate(), None, base, None, 0, 0

            def snapshot(mode, observation_ms):
                seq = (observation_ms - base) // 1002 + 1
                source_ms = base + (seq - 1) * 1002
                value = record(mode, mono=observation_ms / 1000, seq=seq)
                value['faceSleep']['frame']['mono_ms'] = source_ms
                value['ts'] = 1000 + (observation_ms - base) / 1000
                return value

            for consumer_ms in range(base, base + 3600000, 500):
                while next_start + compute_ms <= consumer_ms:
                    latest = (snapshot('off', next_start), snapshot('pass', next_start))
                    next_start += 2000 + compute_ms
                current = snapshot('off', consumer_ms)
                intent = {'mode': 'off', 'awake': False, 'quiet': True, 'quietReason': 'face-sleep',
                          'boot_id': BOOT, 'faceSleep': current['faceSleep']}
                mode = gate.decide(intent, latest[0] if latest else None, consumer_ms / 1000)['mode']
                if mode == 'off' and off_at is None:
                    off_at = consumer_ms
                if off_at is not None and mode != 'off':
                    relights += 1
                if latest and not I.known_awake(latest[1], 1000 + (consumer_ms-base)/1000,
                                                monotonic=consumer_ms/1000, boot_id=BOOT):
                    drops += 1
            with self.subTest(compute_ms=compute_ms):
                self.assertIsNotNone(off_at)
                self.assertEqual(relights, 0)
                self.assertEqual(drops, 0)

    def test_live_read_uses_read_time_not_before_policy_io(self):
        clock = [100.0]

        def read(*args):
            # A newer producer publication arrives during 150ms of local policy work.
            clock[0] += .150
            return json.dumps(dict(FRAME, mono_ms=100100)).encode()

        with patch.object(D.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(D, '_trusted_feed_bytes', side_effect=read), \
                patch.object(D, '_boot_id', return_value=BOOT), \
                patch.object(D, 'load_settings', return_value={}), \
                patch.object(D, 'presence_state', return_value={'mode': 'full', 'status': 'fresh', 'presenceAge': 0}), \
                patch.object(D, 'quiet_reason', return_value=None):
            decision = D.display_state(D.DEFAULTS, now=1000)
        self.assertEqual(decision['faceSleep']['status'], 'fresh')
        self.assertEqual(decision['mode'], 'off')
        self.assertEqual(decision['mono_ms'], 100150)

    def test_control_clock_is_sampled_after_ui_file_io(self):
        clock = [100.0]
        boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()

        def read(*args, **kwargs):
            clock[0] += .150
            value = record('pass', mono=clock[0])
            value['boot_id'] = value['faceSleep']['frame']['boot_id'] = boot
            return value

        state = I.DisplayState(clock=lambda: clock[0], utc=lambda: 1000)
        with patch.object(I, 'read_ui_state', side_effect=read):
            self.assertTrue(state())


if __name__ == '__main__':
    unittest.main()
