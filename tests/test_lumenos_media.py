import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import signal
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('lumenos_media', str(REPO / 'services/lumenos-media/lumenos-media'))
spec = importlib.util.spec_from_loader(loader.name, loader)
M = importlib.util.module_from_spec(spec); loader.exec_module(M)


class FakeProc:
    def __init__(self, path, clip):
        self.path, self.clip = path, clip
        self.returncode = None
        self.signals = []
        self.killed = False
        r, w = os.pipe()
        self.stdout = os.fdopen(r, 'rb', buffering=0)
        self._w = w

    def finish(self, code, report=None):
        if report is not None:
            os.write(self._w, (json.dumps({'component': 'lumenos-gc520', **report}) + '\n').encode())
        os.close(self._w)
        self.returncode = code

    def poll(self):
        return self.returncode

    def send_signal(self, sig):
        self.signals.append(sig)

    def kill(self):
        self.killed = True


class Media(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.registry = self.root / 'assets.json'
        self.write_registry({'loop': {'gc520': '/media/loop.h264', 'fallback': '/media/loop.mp4'},
                             'only-gc520': {'gc520': '/media/a.h264'},
                             'only-fallback': {'fallback': '/media/b.mp4'}})
        self.spawned = []
        self.now = [0.0]
        self.m = M.Manager(self.registry, None, spawn=self.spawn, clock=lambda: self.now[0],
                           registry_owner=os.geteuid(), registry_boundary=self.root)

    def write_registry(self, assets):
        self.registry.write_text(json.dumps({'schema': 1, 'assets': assets}))
        self.registry.chmod(0o644)
        self.root.chmod(0o755)

    def spawn(self, path, clip):
        proc = FakeProc(path, clip)
        self.spawned.append(proc)
        return proc

    def finish(self, code, report=None):
        self.spawned[-1].finish(code, report)
        self.m.poll()

    def test_gc520_first_and_clean_completion(self):
        self.assertEqual(self.m.start('r1', 'loop')['path'], 'gc520')
        self.assertEqual((self.spawned[0].path, self.spawned[0].clip), ('gc520', '/media/loop.h264'))
        self.assertEqual(self.m.status()['state'], 'playing')
        self.finish(0, {'presented': 300, 'uncertain': False})
        self.assertEqual(self.m.status()['state'], 'idle')
        self.assertEqual(self.m.last['result'], 'done')

    def test_refused_before_gpu_falls_back(self):
        self.m.start('r1', 'loop')
        self.finish(2)
        self.assertEqual(len(self.spawned), 2)
        self.assertEqual((self.spawned[1].path, self.spawned[1].clip), ('fallback', '/media/loop.mp4'))
        self.assertEqual(self.m.status()['path'], 'fallback')

    def test_clean_failure_before_presenting_falls_back(self):
        self.m.start('r1', 'loop')
        self.finish(1, {'presented': 0, 'uncertain': False})
        self.assertEqual(self.spawned[-1].path, 'fallback')

    def test_failure_after_presenting_is_not_replayed(self):
        self.m.start('r1', 'loop')
        self.finish(1, {'presented': 12, 'uncertain': False})
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.m.last['result'], 'failed')

    def test_exit1_without_report_is_failed_not_fallback(self):
        self.m.start('r1', 'loop')
        self.finish(1)
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.m.last['result'], 'failed')

    def test_uncertain_blocks_gc520_until_root_clears(self):
        self.m.start('r1', 'loop')
        self.finish(3, {'presented': 5, 'uncertain': True})
        self.assertEqual(len(self.spawned), 1, 'no retry or fallback replay after uncertainty')
        self.assertEqual(self.m.status()['gc520'], 'indeterminate')
        self.assertEqual(self.m.start('r2', 'loop')['path'], 'fallback', 'other block still usable')
        self.finish(0)
        with self.assertRaisesRegex(M.Refused, 'no fallback'):
            self.m.start('r3', 'only-gc520')
        with self.assertRaisesRegex(M.Refused, 'only root'):
            self.m.handle({'op': 'clear-indeterminate'}, 1000)
        self.m.handle({'op': 'clear-indeterminate'}, 0)
        self.assertEqual(self.m.start('r4', 'only-gc520')['path'], 'gc520')

    def test_exit0_with_uncertain_report_is_indeterminate(self):
        self.m.start('r1', 'loop')
        self.finish(0, {'presented': 5, 'uncertain': True})
        self.assertEqual(self.m.status()['gc520'], 'indeterminate')

    def test_user_stop_does_not_fall_back_and_never_kills_gc520(self):
        self.m.start('r1', 'loop')
        self.m.stop()
        self.assertEqual(self.spawned[0].signals, [signal.SIGTERM])
        self.now[0] = 1000
        self.m.poll()
        self.assertFalse(self.spawned[0].killed)
        self.finish(2)
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.m.last['result'], 'stopped')

    def test_fallback_is_killed_after_grace_on_stop(self):
        self.m.start('r1', 'only-fallback')
        self.m.stop()
        self.now[0] = M.STOP_GRACE + 1
        self.m.poll()
        self.assertTrue(self.spawned[0].killed)

    def test_one_playback_at_a_time_and_idempotent_requests(self):
        first = self.m.start('r1', 'loop')
        self.assertEqual(self.m.start('r1', 'loop'), first)
        self.assertEqual(len(self.spawned), 1)
        with self.assertRaisesRegex(M.Refused, 'another playback'):
            self.m.start('r2', 'loop')

    def test_only_registered_assets(self):
        with self.assertRaisesRegex(M.Refused, 'unknown asset'):
            self.m.start('r1', '/etc/shadow')
        self.assertEqual(self.spawned, [])

    def test_registry_must_be_trusted_and_well_formed(self):
        self.registry.chmod(0o666)
        with self.assertRaisesRegex(M.Refused, 'untrusted'):
            self.m.start('r1', 'loop')
        for bad in ({'x': {'gc520': 'relative.h264'}}, {'x': {'gc520': '/a/../etc/passwd'}},
                    {'x': {'other': '/a'}}, {'bad id!': {'gc520': '/a'}}, {'x': {}}):
            with self.subTest(bad=bad):
                self.write_registry(bad)
                with self.assertRaises(M.Refused):
                    self.m.start('r-' + str(id(bad)), 'x')

    def test_missing_registry_means_no_assets(self):
        self.registry.unlink()
        self.assertEqual(M.load_registry(self.registry, os.geteuid(), self.root), {})

    def test_unknown_op_and_bad_start(self):
        with self.assertRaises(M.Refused):
            self.m.handle({'op': 'exec'}, 1000)
        with self.assertRaises(M.Refused):
            self.m.handle({'op': 'start', 'asset_id': 'loop'}, 1000)

    def test_unit_runs_as_mirror_and_binds_to_compositor(self):
        unit = (REPO / 'services/lumenos-media/lumenos-media.service').read_text().splitlines()
        for line in ('User=mirror', 'BindsTo=lumenos-compositor.service', 'Wants=lumenos-gc520-session.service',
                     'RuntimeDirectory=lumenos-media', 'WantedBy=lumenos-compositor.service'):
            self.assertIn(line, unit)


if __name__ == '__main__':
    unittest.main()
