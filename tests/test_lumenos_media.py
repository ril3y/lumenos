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

    def finish(self, code, report=None, text=''):
        if text:
            os.write(self._w, text.encode())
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
        self.marker = self.root / 'indeterminate'
        self.active = self.root / 'active'
        self.m = self.manager()

    def manager(self):
        return M.Manager(self.registry, None, spawn=self.spawn, clock=lambda: self.now[0],
                         registry_owner=os.geteuid(), registry_boundary=self.root, indeterminate=self.marker,
                         active=self.active)

    def write_registry(self, assets):
        self.registry.write_text(json.dumps({'schema': 1, 'assets': assets}))
        self.registry.chmod(0o644)
        self.root.chmod(0o755)

    def spawn(self, path, clip):
        proc = FakeProc(path, clip)
        self.spawned.append(proc)
        return proc

    def finish(self, code, report=None, text=''):
        self.spawned[-1].finish(code, report, text)
        self.m.poll()

    CLEAN = {'uncertain': False, 'cleanup_error': 0, 'software_restored': True}
    REFUSED = 'GC520 player is disabled or lacks a current session authorization.\n' 

    def test_gc520_first_and_clean_completion(self):
        self.assertEqual(self.m.start('r1', 'loop')['path'], 'gc520')
        self.assertEqual((self.spawned[0].path, self.spawned[0].clip), ('gc520', '/media/loop.h264'))
        self.assertEqual(self.m.status()['state'], 'playing')
        self.finish(0, {**self.CLEAN, 'presented': 300})
        self.assertEqual(self.m.status()['state'], 'idle')
        self.assertEqual(self.m.last['result'], 'done')

    def test_only_exact_pre_gpu_refusals_fall_back(self):
        for text in M.PRE_GPU_REFUSALS:
            with self.subTest(text=text):
                self.active.unlink(missing_ok=True)    # previous subtest left its fallback in flight
                self.spawned.clear(); self.m = self.manager()
                self.m.start('r1', 'loop')
                self.finish(2, None, text + '\n')
                self.assertEqual((self.spawned[-1].path, self.spawned[-1].clip), ('fallback', '/media/loop.mp4'))

    def test_other_exit2_is_indeterminate(self):
        self.m.start('r1', 'loop')
        self.finish(2, None, 'something else\n')
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.m.status()['media'], 'indeterminate-until-reboot')

    def test_clean_failure_before_presenting_falls_back(self):
        self.m.start('r1', 'loop')
        self.finish(1, {**self.CLEAN, 'presented': 0})
        self.assertEqual(self.spawned[-1].path, 'fallback')

    def test_failure_after_presenting_is_not_replayed(self):
        self.m.start('r1', 'loop')
        self.finish(1, {**self.CLEAN, 'presented': 12})
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.m.last['result'], 'failed')
        self.assertEqual(self.m.status()['media'], 'available')

    def test_anything_not_proven_clean_quarantines_all_media(self):
        cases = ((1, None), (0, None), (1, {**self.CLEAN, 'presented': 0, 'cleanup_error': -5}),
                 (1, {**self.CLEAN, 'presented': 0, 'software_restored': False}),
                 (1, {'presented': 0, 'cleanup_error': 0, 'software_restored': True}),   # uncertain missing
                 (0, {**self.CLEAN, 'uncertain': True}), (3, {**self.CLEAN, 'presented': 5}),
                 (-9, None), (7, {**self.CLEAN}))
        for code, report in cases:
            with self.subTest(code=code, report=report):
                self.marker.unlink(missing_ok=True); self.active.unlink(missing_ok=True)
                self.spawned.clear(); self.m = self.manager()
                self.m.start('r1', 'loop')
                self.finish(code, report)
                self.assertEqual(len(self.spawned), 1, 'no fallback or retry')
                self.assertEqual(self.m.status()['media'], 'indeterminate-until-reboot')
                for asset in ('loop', 'only-fallback'):
                    with self.assertRaisesRegex(M.Refused, 'until reboot'):
                        self.m.start('r-' + asset, asset)

    def test_quarantine_survives_manager_restart_and_has_no_clear(self):
        self.m.start('r1', 'loop')
        self.finish(3, {**self.CLEAN, 'uncertain': True})
        self.assertTrue(self.marker.exists())
        restarted = self.manager()
        with self.assertRaisesRegex(M.Refused, 'until reboot'):
            restarted.start('r2', 'only-fallback')
        for uid in (0, 1000):
            with self.assertRaisesRegex(M.Refused, 'unknown op'):
                restarted.handle({'op': 'clear-indeterminate'}, uid)

    def test_manager_death_mid_run_quarantines_on_restart(self):
        self.m.start('r1', 'loop')
        self.assertTrue(self.active.exists(), 'latch written before the child runs')
        restarted = self.manager()      # previous manager died: no poll, no classification
        self.assertEqual(restarted.status()['media'], 'indeterminate-until-reboot')
        self.assertIn('restarted while a player run was active', restarted.status()['indeterminate_reason'])
        with self.assertRaisesRegex(M.Refused, 'until reboot'):
            restarted.start('r2', 'only-fallback')
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.active.exists())
        self.assertEqual(self.manager().status()['media'], 'indeterminate-until-reboot')

    def test_active_latch_kept_through_fallback_and_cleared_on_clean_end(self):
        self.m.start('r1', 'loop')
        self.finish(1, {**self.CLEAN, 'presented': 0})
        self.assertTrue(self.active.exists(), 'fallback run is in flight')
        self.finish(0)
        self.assertFalse(self.active.exists())
        self.assertEqual(self.manager().status()['media'], 'available')

    def test_failed_spawn_leaves_no_latch(self):
        def broken(path, clip):
            raise OSError('exec failed')
        self.m.spawn = broken
        with self.assertRaises(OSError):
            self.m.start('r1', 'loop')
        self.assertFalse(self.active.exists())

    def test_user_stop_does_not_fall_back_and_never_kills_gc520(self):
        self.m.start('r1', 'loop')
        self.m.stop()
        self.assertEqual(self.spawned[0].signals, [signal.SIGTERM])
        self.now[0] = 1000
        self.m.poll()
        self.assertFalse(self.spawned[0].killed)
        self.finish(0, {**self.CLEAN, 'presented': 3, 'user_stop': True})
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.m.last['result'], 'stopped')
        self.assertEqual(self.m.status()['media'], 'available')

    def test_forced_fallback_kill_quarantines(self):
        self.m.start('r1', 'only-fallback')
        self.m.stop()
        self.now[0] = M.STOP_GRACE + 1
        self.m.poll()
        self.assertTrue(self.spawned[0].killed)
        self.assertEqual(self.m.status()['media'], 'indeterminate-until-reboot')

    def test_fallback_clean_stop_and_unexpected_signal(self):
        self.m.start('r1', 'only-fallback')
        self.m.stop()
        self.finish(-signal.SIGTERM)
        self.assertEqual((self.m.last['result'], self.m.status()['media']), ('stopped', 'available'))
        self.m.start('r2', 'only-fallback')
        self.finish(-signal.SIGSEGV)
        self.assertEqual(self.m.status()['media'], 'indeterminate-until-reboot')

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

    def test_audio_asset_plays_with_aplay_and_never_quarantines(self):
        self.write_registry({'chime': {'audio': '/media/chime.wav'}, 'loop': {'gc520': '/media/l.h264'}})
        self.m = self.manager()
        self.assertEqual(self.m.start('a1', 'chime'), {'accepted': True, 'path': 'audio', 'asset': 'chime', 'instance': self.m.instance})
        self.assertEqual((self.spawned[-1].path, self.spawned[-1].clip), ('audio', '/media/chime.wav'))
        with self.assertRaises(M.Refused):
            self.m.start('a2', 'loop')                     # one playback at a time
        self.finish(0)
        self.assertEqual(self.m.last['result'], 'done')
        self.m.start('a3', 'chime')
        self.finish(-signal.SIGKILL)                       # unexpected death: failed, not quarantined
        self.assertEqual(self.m.last['result'], 'failed')
        self.assertEqual(self.m.status()['media'], 'available')
        self.m.start('a4', 'chime')
        self.m.stop()
        self.assertEqual(self.spawned[-1].signals, [signal.SIGTERM])
        self.finish(-signal.SIGTERM)
        self.assertEqual(self.m.last['result'], 'stopped')

    def test_audio_stop_escalates_to_kill_without_quarantine(self):
        self.write_registry({'chime': {'audio': '/media/chime.wav'}})
        self.m = self.manager()
        self.m.start('a1', 'chime')
        self.m.stop()
        proc = self.spawned[-1]
        self.now[0] = M.STOP_GRACE
        self.m.poll()
        self.assertFalse(proc.killed)                      # still inside the grace period
        self.now[0] = M.STOP_GRACE + 1
        self.m.poll()
        self.assertTrue(proc.killed)
        self.assertEqual(self.m.status()['state'], 'stopping')   # killed but not yet reaped
        self.assertTrue(self.active.exists())
        self.finish(-signal.SIGKILL)
        self.assertEqual((self.m.status()['state'], self.m.last['result'], self.m.last['killed']),
                         ('idle', 'stopped', True))
        self.assertEqual(self.m.status()['media'], 'available')
        self.assertFalse(self.active.exists())

    def test_real_aplay_ignoring_sigterm_is_killed_and_reaped(self):
        import subprocess, sys, time
        self.write_registry({'chime': {'audio': '/media/chime.wav'}})
        ready = self.root / 'aplay-ready'
        fake_aplay = ('import pathlib, signal, sys, time\n'
                      'signal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
                      'pathlib.Path(sys.argv[1]).touch()\n'
                      'time.sleep(60)\n')
        procs = []

        def spawn(path, clip):
            proc = subprocess.Popen([sys.executable, '-c', fake_aplay, str(ready)], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            procs.append(proc)
            return proc
        self.m = M.Manager(self.registry, None, spawn=spawn, clock=lambda: self.now[0],
                           registry_owner=os.geteuid(), registry_boundary=self.root,
                           indeterminate=self.marker, active=self.active)
        self.addCleanup(lambda: [p.kill() for p in procs if p.poll() is None])
        self.m.start('a1', 'chime')
        proc = procs[0]
        deadline = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < deadline:   # SIGTERM ignored from here on
            time.sleep(0.02)
        self.assertTrue(ready.exists())
        self.m.stop()
        time.sleep(0.3)
        self.m.poll()
        self.assertIsNone(proc.poll())                     # SIGTERM ignored: still running
        self.assertEqual(self.m.status()['state'], 'stopping')
        with self.assertRaisesRegex(M.Refused, 'another playback'):
            self.m.start('a2', 'chime')                    # output not released early
        self.now[0] = M.STOP_GRACE + 1
        deadline = time.monotonic() + 10
        while self.m.child is not None and time.monotonic() < deadline:
            self.m.drain()
            self.m.poll()
            time.sleep(0.05)
        self.assertIsNone(self.m.child)
        self.assertEqual(proc.returncode, -signal.SIGKILL)  # killed and reaped
        self.assertEqual((self.m.status()['state'], self.m.last['result'], self.m.status()['media']),
                         ('idle', 'stopped', 'available'))
        self.assertFalse(self.active.exists())

    def test_gc520_error_message_is_reported_but_never_changes_classification(self):
        self.m.start('r1', 'only-gc520')
        self.finish(1, {**self.CLEAN, 'presented': 0, 'error': -95,
                        'error_message': 'caps refused: \\"range\\" missing'})
        self.assertEqual(self.m.last['result'], 'failed')          # no fallback registered
        self.assertEqual(self.m.last['report']['error_message'], 'caps refused: \\"range\\" missing')
        self.m.start('r2', 'loop')
        self.finish(1, {**self.CLEAN, 'presented': 5, 'error_message': 'x' * 200})
        self.assertEqual((self.m.last['result'], len(self.spawned)), ('failed', 2))
        self.m.start('r3', 'loop')
        self.finish(1, {'uncertain': True, 'cleanup_error': 0, 'software_restored': True,
                        'presented': 0, 'error_message': ''})
        self.assertEqual(self.m.status()['media'], 'indeterminate-until-reboot')

    def test_audio_command_line(self):
        import unittest.mock as mock
        with mock.patch.object(M.subprocess, 'Popen') as popen:
            self.m._spawn('audio', '/media/c.wav')
        self.assertEqual(popen.call_args.args[0], ['/usr/bin/aplay', '-q', '--', '/media/c.wav'])
        self.assertEqual(popen.call_args.kwargs['pass_fds'], ())

    def test_audio_entry_cannot_mix_with_video(self):
        for entry in ({'audio': '/a.wav', 'gc520': '/b.h264'}, {'audio': '/a.wav', 'fallback': '/b.mp4'},
                      {'audio': 'rel.wav'}, {'speaker': '/a.wav'}):
            with self.subTest(entry=entry):
                self.write_registry({'x': entry})
                with self.assertRaises(M.Refused):
                    M.load_registry(self.registry, os.geteuid(), self.root)

    def test_shipped_registry_matches_shipped_assets(self):
        registry = json.loads((REPO / 'services/lumenos-media/assets.json').read_text())
        manifest = json.loads((REPO / 'services/lumenos-media/assets/manifest.json').read_text())
        import hashlib
        for name, info in manifest['files'].items():
            data = (REPO / 'services/lumenos-media/assets' / name).read_bytes()
            self.assertEqual((len(data), hashlib.sha256(data).hexdigest()), (info['bytes'], info['sha256']), name)
        self.assertEqual(registry['assets'], {
            'demo-video': {'gc520': '/usr/share/lumenos/media/demo-video.h264',
                           'fallback': '/usr/share/lumenos/media/demo-video.mp4'},
            'chime': {'audio': '/usr/share/lumenos/media/chime.wav'}})
        self.assertEqual({name: info['license'] for name, info in manifest['files'].items()},
                         {'demo-video.h264': 'CC0-1.0', 'demo-video.mp4': 'CC0-1.0', 'chime.wav': 'CC-BY-3.0'})

    def test_chime_is_the_attributed_freedesktop_sound_not_a_synthesis(self):
        assets = REPO / 'services/lumenos-media/assets'
        chime = json.loads((assets / 'manifest.json').read_text())['files']['chime.wav']
        self.assertEqual((chime['source_package'], chime['source_version'], chime['source_sha256']),
                         ('sound-theme-freedesktop', '0.8-6~deb13u1',
                          'f06d2f85aa1b4c66c2ce5c9cc98459b80a7850cc7454d369529001ca66978199'))
        self.assertEqual(chime['copyright'], 'Dr. Richard Boulanger et al')
        credits = (assets / 'CREDITS.txt').read_text()
        for needle in ('Dr. Richard Boulanger et al', 'Attribution 3.0 Unported', chime['source_sha256']):
            self.assertIn(needle, credits)
        license_text = (REPO / chime['license_text']).read_text()
        self.assertTrue(license_text.startswith('Creative Commons Attribution 3.0 Unported'))
        upstream = (REPO / 'licenses/sound-theme-freedesktop-0.8/CREDITS').read_text()
        self.assertRegex(upstream, r'complete\n\s+Copyright: Dr\. Richard Boulanger et al\n.*\n\s+License: CC-BY Attribution 3\.0')
        generator = (REPO / 'scripts/media/make-demo-assets.py').read_text()
        self.assertNotIn('math.sin', generator)                    # no synthesized audio
        self.assertIn(chime['source_sha256'], generator)           # conversion pins the original
        import wave
        with wave.open(str(assets / 'chime.wav')) as clip:
            self.assertEqual((clip.getnchannels(), clip.getsampwidth(), clip.getframerate()), (2, 2, 48000))
            self.assertAlmostEqual(clip.getnframes() / 48000, 1.089, places=2)

    def test_unit_runs_as_mirror_and_binds_to_compositor(self):
        unit = (REPO / 'services/lumenos-media/lumenos-media.service').read_text().splitlines()
        for line in ('User=mirror', 'BindsTo=lumenos-compositor.service', 'Wants=lumenos-gc520-session.service',
                     'RuntimeDirectory=lumenos-media', 'WantedBy=lumenos-compositor.service'):
            self.assertIn(line, unit)


if __name__ == '__main__':
    unittest.main()


class AppMedia(unittest.TestCase):
    """Installed-app media: a second root-owned registry, a per-request deadline and a fenced stop."""
    write_registry, spawn, finish, manager = Media.write_registry, Media.spawn, Media.finish, Media.manager

    def setUp(self):
        Media.setUp(self)
        self.apps = self.root / 'apps'
        clip = self.apps / 'installed/boo/d1/stream'
        clip.mkdir(parents=True)
        (clip / 'creak.wav').write_bytes(b'RIFF')
        for path in (self.apps, self.apps / 'installed', self.apps / 'installed/boo', self.apps / 'installed/boo/d1', clip):
            path.chmod(0o755)
        (clip / 'creak.wav').chmod(0o644)
        (self.apps / 'media.json').write_text(json.dumps({'schema': 1, 'assets': {'app_boo_creak': {'audio': str(clip / 'creak.wav')}}}))
        (self.apps / 'media.json').chmod(0o644)
        self.m = M.Manager(self.registry, None, spawn=self.spawn, clock=lambda: self.now[0], registry_owner=os.geteuid(),
                           registry_boundary=self.root, indeterminate=self.marker, active=self.active,
                           app_registry=self.apps / 'media.json', app_root=self.apps)

    SHA = __import__('hashlib').sha256(b'RIFF').hexdigest()

    def start(self, rid='r1', deadline=4, lease=2, sha=None):
        return self.m.start(rid, 'app_boo_creak', deadline, lease, sha or self.SHA)

    def test_app_media_needs_deadline_lease_and_hash_and_stops_at_the_deadline(self):
        for args in ((None, 2, self.SHA), (4, None, self.SHA), (4, 2, None)):
            with self.assertRaisesRegex(M.Refused, 'deadline_s, lease_s and sha256'):
                self.m.start('r0', 'app_boo_creak', *args)
        self.start(lease=5)
        for now in (1.0, 2.0, 3.0):
            self.now[0] = now
            self.m.renew('r1', self.m.instance, 5)
        self.now[0] = 3.9
        self.m.poll()
        self.assertEqual(self.spawned[-1].signals, [])
        self.m.renew('r1', self.m.instance, 5)
        self.assertEqual(self.m.lease_end, 4.0, 'a lease never outlives the deadline')
        self.now[0] = 4.0
        self.m.poll()
        self.assertEqual(self.spawned[-1].signals, [signal.SIGTERM])
        self.finish(0)
        self.assertEqual((self.m.last['result'], self.m.last['deadline']), ('stopped', True))

    def test_a_lapsed_lease_stops_the_run(self):
        self.start(lease=2)
        self.now[0] = 1.5
        self.m.poll()
        self.assertEqual(self.spawned[-1].signals, [])
        self.now[0] = 2.0  # the caller stopped renewing (card gone, controller dead)
        self.m.poll()
        self.assertEqual(self.spawned[-1].signals, [signal.SIGTERM])
        with self.assertRaisesRegex(M.Refused, 'not current'):
            self.m.renew('r1', self.m.instance, 2)

    def test_an_expired_lease_is_never_revived_before_poll(self):
        self.start(lease=2)
        self.now[0] = 3.0  # lapsed; no poll has run yet
        with self.assertRaisesRegex(M.Refused, 'lapsed'):
            self.m.renew('r1', self.m.instance, 2)
        self.assertEqual(self.spawned[-1].signals, [signal.SIGTERM])

    def test_renew_is_fenced(self):
        self.start()
        for rid, inst in (('r2', self.m.instance), ('r1', 'restarted')):
            with self.assertRaisesRegex(M.Refused, 'not current'):
                self.m.renew(rid, inst, 2)

    def test_plays_the_verified_bytes_from_memory_not_the_path(self):
        with self.assertRaisesRegex(M.Refused, 'admitted sha256'):
            self.start(sha='0' * 64)
        self.assertEqual(self.spawned, [])
        self.start()
        clip = self.spawned[-1].clip
        self.assertRegex(clip, r'^/dev/fd/\d+$')
        held = int(clip.rsplit('/', 1)[1])
        self.assertEqual(os.pread(held, 16, 0), b'RIFF')
        with self.assertRaises(OSError):
            os.pwrite(held, b'XXXX', 0)  # sealed
        self.finish(0)
        with self.assertRaises(OSError):
            os.fstat(held)  # released when the run ends

    def test_fenced_stop_refuses_another_run(self):
        self.start()
        with self.assertRaisesRegex(M.Refused, 'not current'):
            self.m.handle({'op': 'stop', 'expect_request_id': 'r-other'}, 0)
        self.assertEqual(self.spawned[-1].signals, [])
        with self.assertRaisesRegex(M.Refused, 'manager instance'):
            self.m.handle({'op': 'stop', 'expect_request_id': 'r1', 'expect_instance': 'restarted'}, 0)
        self.m.handle({'op': 'stop', 'expect_request_id': 'r1', 'expect_instance': self.m.instance}, 0)
        self.assertEqual(self.spawned[-1].signals, [signal.SIGTERM])

    def test_app_paths_must_stay_under_installed_and_image_ids_keep_their_prefix(self):
        (self.apps / 'media.json').write_text(json.dumps({'schema': 1, 'assets': {'app_boo_x': {'audio': str(self.registry)}}}))
        (self.apps / 'media.json').chmod(0o644)
        with self.assertRaisesRegex(M.Refused, 'must live under'):
            self.m.start('r2', 'app_boo_x', 4, 2, self.SHA)
        self.write_registry({'app_fake_x': {'audio': '/media/x.wav'}})
        with self.assertRaisesRegex(M.Refused, 'app_ prefix'):
            self.m.start('r3', 'app_fake_x', 4, 2, self.SHA)
