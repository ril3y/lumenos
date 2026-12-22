#!/usr/bin/env python3
"""Sensor lifecycle/frame tests with synthetic bytes; no camera or controls."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]


def load(name):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / 'rootfs/overlay/usr/local/sbin' / name))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec); loader.exec_module(module)
    return module


class EndLoop(BaseException):
    pass


class SensorTests(unittest.TestCase):
    def test_exit_cleanup_retries_only_unfinished_restore(self):
        light = load('lumenos-lightsensor')
        light.restore_auto = mock.Mock(return_value=False)
        light.exit_cleanup(); light.restore_auto.assert_not_called()
        light._pending_restore = '/dev/synthetic'
        light.exit_cleanup()
        self.assertEqual(light._pending_restore, '/dev/synthetic')
        light.restore_auto.return_value = True
        light.exit_cleanup()
        self.assertIsNone(light._pending_restore)

    def test_successful_measurement_clears_exit_cleanup(self):
        light = load('lumenos-lightsensor')
        light._ctl = lambda *args: SimpleNamespace(returncode=0)
        light.grab_luma = lambda: (95, 25)
        with mock.patch.object(light.time, 'sleep'):
            self.assertEqual(light.measure('/dev/synthetic'), (95, 25))
        self.assertIsNone(light._pending_restore)

    def test_exposure_setup_timeout_restores_both_controls(self):
        light = load('lumenos-lightsensor'); commands = []
        def ctl(dev, *args):
            commands.append(args[-1])
            if args[-1].startswith('exposure='):
                raise subprocess.TimeoutExpired('v4l2-ctl', 5)
            return SimpleNamespace(returncode=0)
        light._ctl = ctl
        with self.assertRaises(subprocess.TimeoutExpired): light.measure('/dev/synthetic')
        self.assertEqual(commands[-2:], ['auto_exposure=0', 'gain_automatic=1'])

    def test_sigterm_during_settle_restores_controls(self):
        light = load('lumenos-lightsensor'); commands = []
        light._ctl = lambda dev, *args: (commands.append(args[-1]) or SimpleNamespace(returncode=0))
        with mock.patch.object(light.time, 'sleep', side_effect=lambda _: light.stop(15, None)):
            with self.assertRaises(SystemExit): light.measure('/dev/synthetic')
        self.assertEqual(commands[-2:], ['auto_exposure=0', 'gain_automatic=1'])

    def test_failed_restore_still_attempts_other_control(self):
        light = load('lumenos-lightsensor'); commands = []
        def ctl(dev, *args):
            commands.append(args[-1])
            if args[-1] == 'auto_exposure=0': raise subprocess.TimeoutExpired('v4l2-ctl', 5)
            return SimpleNamespace(returncode=0)
        light._ctl = ctl
        self.assertFalse(light.restore_auto('/dev/synthetic'))
        self.assertEqual(commands, ['auto_exposure=0', 'gain_automatic=1'])

    def test_late_camera_is_rediscovered(self):
        light = load('lumenos-lightsensor')
        with tempfile.TemporaryDirectory() as tmp:
            light.OUT = Path(tmp) / 'light.json'; light.measure = lambda _: (50, 25)
            discover = mock.Mock(side_effect=[None, '/dev/synthetic']); light.find_exposure_subdev = discover
            with mock.patch.object(light.time, 'sleep', side_effect=[None, EndLoop()]):
                with self.assertRaises(EndLoop): light.main()
            self.assertEqual(discover.call_count, 2)
            self.assertTrue(json.loads(light.OUT.read_text())['ok'])

    def test_light_short_frame_is_unavailable(self):
        light = load('lumenos-lightsensor'); light.W = light.H = 2
        def ctl(dev, *args):
            path = next(a.split('=', 1)[1] for a in args if a.startswith('--stream-to='))
            Path(path).write_bytes(b'partial')
            return SimpleNamespace(returncode=0)
        light._ctl = ctl
        self.assertEqual(light.grab_luma(), (None, 0))


if __name__ == '__main__':
    unittest.main()
