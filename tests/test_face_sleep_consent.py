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

    def test_control_requires_boot_monotonic_and_fresh_valid_frame(self):
        good = record('pass')
        self.assertTrue(I.known_awake(good, 1000, monotonic=100, boot_id=BOOT))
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
        for mono in (102, 104.999):
            self.assertEqual(gate.decide(self.intent(mono), record(mono=mono), mono)['mode'], 'full')
        self.assertEqual(gate.decide(self.intent(105), record(mono=105), 105)['mode'], 'off')
        # Any lost evidence immediately restores light and restarts the grace.
        self.assertEqual(gate.decide(self.intent(106), None, 106)['mode'], 'full')
        self.assertEqual(gate.decide(self.intent(107), record(mono=107), 107)['mode'], 'full')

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

    def test_main_uses_the_guarded_path_for_initial_and_periodic_application(self):
        # The function is an independently testable production seam; main must use it
        # both before its first sysfs write and on subsequent polls.
        source = (ROOT / 'services/lumenos-dim/lumenos-dim.py').read_text()
        self.assertIn('initial = backlight_state(cfg, gate=off_gate)', source)
        self.assertIn('mode = backlight_state(cfg, gate=off_gate)', source)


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


if __name__ == '__main__':
    unittest.main()
