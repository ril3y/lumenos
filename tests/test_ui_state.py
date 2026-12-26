"""Native policy -> UI bridge; regular fixtures only, no backlight/camera/service."""
import datetime
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


BRIDGE = module('ui_native_bridge', 'ui/lumenos-ui/lumenos-ui-state.py')
DIM = module('ui_shared_dim_policy', 'services/lumenos-dim/lumenos-dim.py')


class NativeState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = dict(DIM.DEFAULTS, PRESENCE_FILE=str(self.root / 'presence'),
                        SOURCE_HEARTBEAT_FILE=str(self.root / 'health'),
                        SETTINGS_FILE=str(self.root / 'settings.json'),
                        MANUAL_WAKE_FILE=str(self.root / 'manual.json'))
        self.light = patch.object(BRIDGE, 'LIGHT', str(self.root / 'light.json'))
        self.light.start();self.addCleanup(self.light.stop)

    def state(self, now=1000, mono=100):
        return BRIDGE.compute(now, mono, policy=DIM, config=self.cfg)

    def test_ui_and_dimmer_share_full_predim_off_and_dead_source_decisions(self):
        (self.root / 'health').write_text('100')
        for stamp, want, awake in ((999, 'full', True), (945, 'predim', True), (900, 'off', False)):
            with self.subTest(stamp=stamp):
                (self.root / 'presence').write_text(str(stamp))
                state = self.state()
                self.assertEqual(state['backlightMode'], DIM.display_mode(self.cfg, 1000, 100))
                self.assertEqual(state['backlightMode'], want)
                self.assertEqual(state['awake'], awake)
                self.assertEqual(state['presenceStatus'], 'fresh')
                self.assertEqual(state['presenceAge'], 1000-stamp)
        (self.root / 'health').write_text('90')
        self.assertTrue(self.state()['awake'])
        self.assertEqual(self.state()['presenceStatus'], 'unavailable')

    def test_face_sleep_feed_reaches_ui_and_dimmer_identically(self):
        (self.root / 'health').write_text('100')
        (self.root / 'presence').write_text('999')                      # someone just moved
        for face, mode, awake, reason in (({'mode': 'off', 'status': 'fresh', 'why': 'sleep'}, 'off', False, 'face-sleep'),
                                          ({'mode': 'full', 'status': 'fresh', 'why': 'motion'}, 'full', True, None),
                                          ({'mode': 'pass', 'status': 'missing', 'why': None}, 'full', True, None)):
            with self.subTest(face=face['mode']), patch.object(DIM, 'face_sleep_decision', return_value=face):
                state = self.state()
                self.assertEqual(state['backlightMode'], DIM.display_mode(self.cfg, 1000, 100))
                self.assertEqual((state['backlightMode'], state['awake'], state['quietReason']), (mode, awake, reason))
                self.assertEqual(state['faceSleep'], face)

    def test_old_motion_alone_cannot_strand_pixels_asleep(self):
        (self.root / 'presence').write_text('1')
        self.assertTrue(self.state()['awake'])
        (self.root / 'health').write_text('nan')
        self.assertTrue(self.state()['awake'])
        (self.root / 'health').write_text('101')
        self.assertTrue(self.state()['awake'])

    def test_quiet_hours_override_dead_feeder_and_idle_setting_matches_both(self):
        (self.root / 'settings.json').write_text(json.dumps({'quietHours':{
            'enabled':True,'start':'22:00','end':'06:30','allowManualWake':False}}))
        now = datetime.datetime(2026,12,6,23,0).timestamp()
        state = self.state(now)
        self.assertFalse(state['awake']);self.assertTrue(state['quiet'])
        self.assertEqual(state['backlightMode'], 'off')
        self.assertEqual(state['presenceStatus'], 'unavailable')
        (self.root / 'settings.json').write_text('{"idleSleepSec":20}')
        (self.root / 'health').write_text('100');(self.root / 'presence').write_text('970')
        self.assertEqual(self.state()['backlightMode'], 'off')

    def test_missing_old_or_untrusted_policy_keeps_ui_awake(self):
        with patch.object(BRIDGE, 'get_policy', side_effect=FileNotFoundError):
            state = BRIDGE.compute(1000,100)
        self.assertTrue(state['awake']);self.assertEqual(state['policyStatus'], 'unavailable')
        class OldPolicy:
            pass
        self.assertTrue(BRIDGE.compute(1000,100,policy=OldPolicy(),config=self.cfg)['awake'])

    def test_light_validation_rejects_future_stale_nonfinite_boolean_and_bad_shapes(self):
        path = self.root / 'light.json'
        for value, stamp in ((float('nan'),1000), (float('inf'),1000), (True,1000),
                             (-.1,1000),(1.1,1000),(.2,1100),(.2,900)):
            path.write_text(json.dumps({'ok':True,'level':value,'ts':stamp}))
            self.assertIsNone(self.state()['light'])
        path.write_text(json.dumps({'ok':True,'level':.6,'ts':1000}))
        self.assertEqual(self.state()['scene'],'day');self.assertEqual(self.state()['light'],.6)
        path.write_text('[]');self.assertIsNone(self.state()['light'])

    def test_scalar_fifo_symlink_or_oversize_never_blocks_bridge(self):
        source = self.root / 'presence'
        os.mkfifo(source);self.assertTrue(self.state()['awake']);source.unlink()
        source.symlink_to(self.root / 'missing');self.assertTrue(self.state()['awake']);source.unlink()
        source.write_text('1'*129);self.assertTrue(self.state()['awake'])
        light = self.root / 'light.json';os.mkfifo(light)
        self.assertIsNone(self.state()['light'])

    def test_policy_loader_checks_trust_before_executing(self):
        self.root.chmod(0o700)
        source = self.root / 'policy.py'
        source.write_bytes((REPO / 'services/lumenos-dim/lumenos-dim.py').read_bytes())
        source.chmod(0o644)
        loaded = BRIDGE.load_policy(source,owner=os.getuid(),trust_root=self.root)
        self.assertEqual(loaded.POLICY_API,1)
        self.assertTrue(callable(loaded.display_state))
        source.chmod(0o666)
        with self.assertRaisesRegex(ValueError,'trusted'):BRIDGE.load_policy(source,owner=os.getuid(),trust_root=self.root)
        source.chmod(0o644);link=self.root/'link.py';link.symlink_to(source)
        with self.assertRaisesRegex(ValueError,'trusted'):BRIDGE.load_policy(link,owner=os.getuid(),trust_root=self.root)

    def test_runtime_publication_replaces_symlink_without_following_it(self):
        victim = self.root/'victim';victim.write_text('unchanged')
        output = self.root/'state.json';output.symlink_to(victim)
        with patch.object(BRIDGE,'OUT',str(output)):
            BRIDGE.write_state(self.state())
        self.assertEqual(victim.read_text(),'unchanged');self.assertFalse(output.is_symlink())
        self.assertTrue(json.loads(output.read_text())['awake'])
        self.assertEqual(output.stat().st_mode&0o777,0o644)


if __name__ == '__main__':
    unittest.main()
