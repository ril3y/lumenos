"""Hardware-free paired-run and protocol lifetime checks. No target processes are run."""
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('media_stage_test', str(ROOT / 'services/lumenos-media/lumenos-media'))
M = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(M)
S = M.STAGE


class Child:
    def __init__(self, video=True):
        self.returncode = None
        self.signals, self.killed = [], False
        self._fds = []
        self.stdin = self.stdout = None
        if video:
            read, write = os.pipe()
            self.stdin = os.fdopen(write, 'wb', buffering=0)
            self.command_reader = read
            self._fds.append(read)
            read, write = os.pipe()
            self.stdout = os.fdopen(read, 'rb', buffering=0)
            self.output_writer = write
            self._fds.append(write)
        read, write = os.pipe()
        self.stderr = os.fdopen(read, 'rb', buffering=0)
        self.error_writer = write
        self._fds.append(write)

    def poll(self):
        return self.returncode

    def send_signal(self, sig):
        self.signals.append(sig)

    def kill(self):
        self.killed = True

    def emit(self, record):
        os.write(self.output_writer, (json.dumps(record, separators=(',', ':')) + '\n').encode())

    def finish(self, code):
        self.returncode = code
        for fd in list(self._fds):
            if fd != getattr(self, 'command_reader', None):
                os.close(fd)
                self._fds.remove(fd)

    def close(self):
        for pipe in (self.stdin, self.stdout, self.stderr):
            if pipe is not None:
                pipe.close()
        for fd in self._fds:
            os.close(fd)
        self._fds.clear()


class PairTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000_000
        self.children, self.pairs = [], []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for pair in self.pairs:
            pair.close_inputs()
        for child in self.children:
            child.close()

    def config(self):
        return {'v': 1, 'run': 'app-' + 'a' * 32, 'instance': 'b' * 16,
                'boot': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                'control_generation': 'c' * 32, 'own_epoch': 'd' * 32,
                'ind_seq': 12, 'state': 'mic-listening',
                'first_frame_deadline_ns': self.now + 2_000_000_000,
                'deadline_ns': self.now + 6_000_000_000}

    def child(self, video=True):
        child = Child(video)
        self.children.append(child)
        return child

    def pair(self, audio=True, lease=3):
        inputs = {'video': S.sealed(b'qualified-fixture'), 'atlas': S.sealed(bytes(S.ATLAS_BYTES))}
        if audio:
            inputs['audio'] = S.sealed(b'admitted-wav')
        pair = S.Pair(self.config(), inputs, lease, player='not-run', aplay='not-run',
                      clock_ns=lambda: self.now, spawn_video=self.child,
                      spawn_audio=lambda: self.child(False))
        self.pairs.append(pair)
        pair.start()
        return pair

    def progress(self, pair, **kwargs):
        return {'t': 'progress', **pair.binding(), 'pseq': 1, 'pts_ns': self.now,
                'presented': 1, 'ind_seq': pair.config['ind_seq'], 'state': pair.config['state'], **kwargs}

    def show(self, pair, **kwargs):
        pair.video.emit(self.progress(pair, **kwargs))
        pair.poll()

    def exit(self, pair, reason='eos', code=0, retire=True):
        pair.video.emit({'t': 'exit', **pair.binding(), 'reason': reason, 'error': 0,
                         'presented': pair.status()['presented']})
        if retire:
            pair.video.emit({'t': 'retired', **pair.binding(), 'software_restored': True})
        pair.video.finish(code)

    def test_audio_waits_for_first_exact_current_tag(self):
        pair = self.pair()
        self.assertIsNone(pair.audio)
        pair.overlay(13, 'mic-recording')
        self.show(pair)  # an older buffer keeps its tag, but cannot admit audio/current custody
        self.assertIsNone(pair.audio)
        self.now += 1000
        self.show(pair, pseq=2, presented=2, ind_seq=13, state='mic-recording')
        self.assertTrue(pair.audio_started)
        self.assertEqual(pair.phase, 'native')
        self.assertNotIn('presented', pair.status()['last_presented'])

    def test_startup_allowance_never_restarts_and_audio_does_not_start_after_expiry(self):
        pair = self.pair(lease=0.5)
        self.now += 600_000_000
        self.show(pair)
        self.assertIsNone(pair.audio)
        self.assertEqual(pair.phase, 'retiring')
        self.assertIn(signal.SIGTERM, pair.video.signals)

    def test_renew_before_presentation_refuses_without_extending_startup(self):
        pair = self.pair()
        end = pair.lease_end
        with self.assertRaises(S.StageError):
            pair.renew(5)
        self.assertEqual(pair.lease_end, end)
        self.assertEqual(pair.phase, 'starting')

    def test_late_renew_is_terminal_even_without_a_poll(self):
        pair = self.pair(lease=0.5)
        self.show(pair)
        self.now += 600_000_000
        with self.assertRaises(S.StageError):
            pair.renew(5)
        self.assertEqual(pair.phase, 'retiring')
        self.assertIn(signal.SIGTERM, pair.video.signals)
        self.assertIn(signal.SIGTERM, pair.audio.signals)

    def test_first_command_and_subsequent_duplicate_rules(self):
        pair = self.pair()
        with self.assertRaises(S.StageError):
            pair.overlay(12, 'mic-listening')
        with self.assertRaises(S.StageError):
            pair.overlay(11, 'none')
        self.assertEqual(pair.overlay(13, 'mic-recording'), {'updated': True})
        self.assertEqual(pair.overlay(13, 'mic-recording'), {'updated': False})
        with self.assertRaises(S.StageError):
            pair.overlay(13, 'none')
        self.assertEqual(pair.phase, 'retiring')

    def test_old_buffer_after_overlay_change_is_not_relabelled_or_renewed(self):
        pair = self.pair()
        self.show(pair)
        pair.overlay(13, 'mic-recording')
        self.now += 1000
        self.show(pair, pseq=2, presented=2)  # already queued under the old held tag
        self.assertEqual(pair.phase, 'native')
        end = pair.lease_end
        with self.assertRaisesRegex(S.StageError, 'overlay not presented'):
            pair.renew(5)
        self.assertEqual(pair.lease_end, end)
        self.assertEqual(pair.status()['last_presented']['ind_seq'], 12)
        self.now += 1000
        self.show(pair, pseq=3, presented=3, ind_seq=13, state='mic-recording')
        self.assertEqual(pair.renew(3), {'renewed': True})

    def test_bad_progress_binding_counter_clock_and_schema_stop(self):
        for changes in ({'run': 'app-' + 'f' * 32}, {'own_epoch': 'e' * 32}, {'pts_ns': self.now + 1},
                        {'pseq': True}, {'ind_seq': 999}, {'state': 'unknown'}, {'extra': 1}):
            with self.subTest(changes=changes):
                pair = self.pair()
                self.show(pair, **changes)
                self.assertEqual(pair.phase, 'retiring')
                self.assertIsNone(pair.audio)
        pair = self.pair()
        self.show(pair)
        self.show(pair)
        self.assertEqual(pair.phase, 'retiring')

    def test_partial_oversized_duplicate_fields_and_retirement_variants_refuse(self):
        for raw in (b'x' * 512, b'{"t":"progress","t":"retired"}\n',
                    json.dumps({'t': 'retired', **self.config(), 'error': 1}).encode() + b'\n'):
            pair = self.pair()
            os.write(pair.video.output_writer, raw)
            pair.poll()
            self.assertEqual(pair.phase, 'retiring')

    def test_stale_receipt_and_repeated_presentation_never_refresh_custody(self):
        pair = self.pair()
        self.show(pair)
        self.now += 1_000_000_000
        pair.poll()
        self.assertEqual(pair.phase, 'retiring')
        with self.assertRaises(S.StageError):
            pair.renew(5)

    def test_command_backpressure_cannot_block_stop(self):
        pair = self.pair()
        try:
            while True:
                os.write(pair.video.stdin.fileno(), b'x' * 4096)
        except BlockingIOError:
            pass
        with self.assertRaises(S.StageError):
            pair.overlay(13, 'none')
        self.assertEqual(pair.phase, 'retiring')
        self.assertIn(signal.SIGTERM, pair.video.signals)

    def test_pipe_eof_or_zero_exit_is_not_retirement(self):
        pair = self.pair()
        pair.video.finish(0)
        pair.poll()
        self.assertEqual(pair.phase, 'quarantined')
        self.assertFalse(pair.native_retired())

    def test_both_children_and_fds_retire_before_fresh_paint_barrier(self):
        pair = self.pair()
        self.show(pair)
        held = list(pair.inputs.values())
        self.exit(pair)
        pair.poll()
        self.assertEqual(pair.phase, 'retiring')
        self.assertFalse(pair.closed)
        pair.audio.finish(0)
        pair.poll()
        self.assertEqual(pair.phase, 'restoring')
        self.assertTrue(pair.native_retired())
        for fd in held:
            with self.assertRaises(OSError):
                os.fstat(fd)
        with self.assertRaises(S.StageError):
            pair.restored(True)
        stale = S.RestorationProof(pair.config, 'e' * 32, self.now - 500_000_000)
        with self.assertRaises(S.StageError):
            pair.restored(stale)
        pair.restored(S.RestorationProof(pair.config, 'e' * 32, self.now))
        self.assertEqual(pair.phase, 'retired')

    def test_audio_eos_can_come_first_but_video_eos_stops_audio(self):
        pair = self.pair()
        self.show(pair)
        pair.audio.finish(0)
        pair.poll()
        self.assertEqual(pair.phase, 'native')
        self.exit(pair)
        pair.poll()
        self.assertEqual(pair.phase, 'restoring')

    def test_failed_audio_start_and_forced_video_kill_quarantine(self):
        pair = self.pair()
        def fail():
            raise OSError('no PCM')
        pair.spawn_audio = fail
        self.show(pair)
        self.assertEqual(pair.reason, 'stage_audio_failed')
        self.assertEqual(pair.phase, 'retiring')
        self.now += 10_000_000_000
        pair.poll()
        self.assertTrue(pair.video.killed)
        pair.video.finish(-signal.SIGKILL)
        pair.poll()
        self.assertEqual(pair.phase, 'quarantined')

    def test_exact_fd_limits_and_unsealed_fd_refuse(self):
        config = self.config()
        read, write = os.pipe()
        try:
            with self.assertRaises((S.StageError, OSError)):
                S.Pair(config, {'video': read, 'atlas': write}, 3, player='not-run', aplay='not-run')
        finally:
            os.close(read)
            os.close(write)

    def test_real_children_get_only_their_sealed_inputs_and_both_are_reaped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / 'video.py'
            audio = root / 'audio.py'
            video.write_text('''#!/usr/bin/python3
import ctypes,fcntl,json,os,sys,time
a=ctypes.c_int();assert ctypes.CDLL(None).prctl(2,ctypes.byref(a),0,0,0)==0 and a.value==15
a=sys.argv[1:];fds={a[i]:int(a[i+1]) for i in range(1,len(a),2)}
c=json.loads(os.pread(fds['--config-fd'],4096,0))
for fd in fds.values():
 assert fcntl.fcntl(fd,fcntl.F_GET_SEALS)&15==15
assert os.pread(fds['--video-fd'],100,0)==b'qualified-fixture'
for entry in os.listdir('/proc/self/fd'):
 try: assert os.pread(int(entry),100,0)!=b'admitted-wav'
 except OSError: pass
b={k:c[k] for k in ('run','instance','own_epoch')}
print(json.dumps(dict(t='progress',**b,pseq=1,pts_ns=time.monotonic_ns(),presented=1,ind_seq=c['ind_seq'],state=c['state'])),flush=True)
time.sleep(.1)
print(json.dumps(dict(t='exit',**b,reason='eos',error=0,presented=1)),flush=True)
for fd in fds.values():os.close(fd)
print(json.dumps(dict(t='retired',**b,software_restored=True)),flush=True)
''')
            audio.write_text('''#!/usr/bin/python3
import ctypes,fcntl,os,sys,time
a=ctypes.c_int();assert ctypes.CDLL(None).prctl(2,ctypes.byref(a),0,0,0)==0 and a.value==15
fd=int(sys.argv[-1].rsplit('/',1)[-1]);assert fcntl.fcntl(fd,fcntl.F_GET_SEALS)&15==15
assert os.pread(fd,100,0)==b'admitted-wav'
time.sleep(20)
''')
            video.chmod(0o755)
            audio.chmod(0o755)
            inputs = {'video': S.sealed(b'qualified-fixture'), 'atlas': S.sealed(bytes(S.ATLAS_BYTES)),
                      'audio': S.sealed(b'admitted-wav')}
            config = self.config()
            now = time.monotonic_ns()
            config['first_frame_deadline_ns'], config['deadline_ns'] = now + 2_000_000_000, now + 6_000_000_000
            pair = S.Pair(config, inputs, 3, player=str(video), aplay=str(audio))
            self.pairs.append(pair)
            pair.start()
            try:
                end = time.monotonic() + 4
                while pair.phase not in ('restoring', 'quarantined') and time.monotonic() < end:
                    pair.poll()
                    time.sleep(.01)
                self.assertEqual(pair.phase, 'restoring', pair.status())
                self.assertTrue(pair.audio_started)
                self.assertEqual(pair.video.returncode, 0)
                self.assertIsNotNone(pair.audio.returncode)
                self.assertTrue(pair.closed)
            finally:
                for child in (pair.video, pair.audio):
                    if child is not None and child.poll() is None:
                        child.kill()
                        child.wait()
                pair.close_inputs()
                for child in (pair.video, pair.audio):
                    for name in ('stdin', 'stdout', 'stderr'):
                        pipe = getattr(child, name, None)
                        if pipe is not None:
                            pipe.close()

    def test_threaded_or_credential_changing_launch_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / 'child'
            executable.write_text('#!/bin/sh\nexit 0\n')
            executable.chmod(0o4755)
            with self.assertRaisesRegex(S.StageError, 'credentials'):
                S.spawn_boundary(str(executable))
            executable.chmod(0o755)
            event = threading.Event()
            thread = threading.Thread(target=event.wait)
            thread.start()
            try:
                with self.assertRaisesRegex(S.StageError, 'single-threaded'):
                    S.spawn_boundary(str(executable))
            finally:
                event.set()
                thread.join()

    def test_manager_death_stops_both_real_children(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, audio, pids = root / 'video', root / 'audio', root / 'pids.json'
            video.write_text('''#!/usr/bin/python3
import json,os,sys,time
a=sys.argv[1:];f={a[i]:int(a[i+1]) for i in range(1,len(a),2)};c=json.loads(os.pread(f['--config-fd'],4096,0));b={k:c[k] for k in ('run','instance','own_epoch')}
print(json.dumps(dict(t='progress',**b,pseq=1,pts_ns=time.monotonic_ns(),presented=1,ind_seq=c['ind_seq'],state=c['state'])),flush=True)
time.sleep(20)
''')
            audio.write_text('#!/usr/bin/python3\nimport time\ntime.sleep(20)\n')
            video.chmod(0o755)
            audio.chmod(0o755)
            driver = '''import importlib.machinery,importlib.util,json,os,pathlib,sys,time
l=importlib.machinery.SourceFileLoader('manager',sys.argv[1]);m=importlib.util.module_from_spec(importlib.util.spec_from_loader(l.name,l));l.exec_module(m);s=m.STAGE;n=time.monotonic_ns()
c={'v':1,'run':'app-'+'a'*32,'instance':'b'*16,'boot':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'control_generation':'c'*32,'own_epoch':'d'*32,'ind_seq':1,'state':'none','first_frame_deadline_ns':n+2000000000,'deadline_ns':n+6000000000}
p=s.Pair(c,{'video':s.sealed(b'video'),'atlas':s.sealed(bytes(s.ATLAS_BYTES)),'audio':s.sealed(b'wav')},3,player=sys.argv[2],aplay=sys.argv[3]);p.start()
end=time.monotonic()+1.5
while p.audio is None and time.monotonic()<end:p.poll();time.sleep(.01)
assert p.audio is not None
pathlib.Path(sys.argv[4]).write_text(json.dumps([p.video.pid,p.audio.pid]));os._exit(0)
'''
            result = subprocess.run([sys.executable, '-I', '-c', driver,
                                     str(ROOT / 'services/lumenos-media/lumenos-media'), str(video), str(audio), str(pids)],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            children = json.loads(pids.read_text())
            def running(pid):
                try:
                    return Path('/proc/%d/stat' % pid).read_text().split(') ', 1)[1][0] not in ('Z', 'X')
                except FileNotFoundError:
                    return False
            try:
                end = time.monotonic() + 2
                while any(running(pid) for pid in children) and time.monotonic() < end:
                    time.sleep(.01)
                self.assertFalse(any(running(pid) for pid in children), children)
            finally:
                for pid in children:
                    if running(pid):
                        os.kill(pid, signal.SIGKILL)


class ManagerStageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.root.chmod(0o755)
        self.now = 1.0
        self.children = []
        self.addCleanup(self.cleanup)
        installed = self.root / 'apps/installed/boo'
        installed.mkdir(parents=True)
        self.video, self.audio = installed / 'face.h264', installed / 'sound.wav'
        self.video.write_bytes(b'admitted-h264')
        self.audio.write_bytes(b'admitted-wav')
        registry = self.root / 'assets.json'
        registry.write_text('{"schema":1,"assets":{}}')
        apps = self.root / 'apps/media.json'
        apps.write_text(json.dumps({'schema': 1, 'assets': {'app_boo_face': {'gc520': str(self.video)},
                                                         'app_boo_sound': {'audio': str(self.audio)}}}))
        self.atlas, meta = self.root / 'atlas.argb', self.root / 'atlas.json'
        self.atlas.write_bytes(bytes(S.ATLAS_BYTES))
        meta.write_text(json.dumps({'schema': 1, 'bytes': S.ATLAS_BYTES,
                                   'sha256': hashlib.sha256(self.atlas.read_bytes()).hexdigest()}))
        for path in self.root.rglob('*'):
            path.chmod(0o755 if path.is_dir() else 0o644)
        self.manager = M.Manager(registry, None, registry_owner=os.geteuid(), registry_boundary=self.root,
                                 indeterminate=self.root / 'quarantine', active=self.root / 'active',
                                 app_registry=apps, app_root=self.root / 'apps', clock=lambda: self.now,
                                 stage_atlas=self.atlas, stage_atlas_meta=meta,
                                 stage_spawn_video=lambda _: self.child(), stage_spawn_audio=lambda _: self.child(False))
        self.request = {'op': 'stage-start', 'request_id': 'app-' + 'a' * 32,
                        'video': {'asset_id': 'app_boo_face', 'sha256': hashlib.sha256(self.video.read_bytes()).hexdigest()},
                        'audio': {'asset_id': 'app_boo_sound', 'sha256': hashlib.sha256(self.audio.read_bytes()).hexdigest()},
                        'overlay': None, 'authority': 'c' * 32, 'lease_s': 3}

    def child(self, video=True):
        self.assertTrue((self.root / 'active').exists(), 'pending latch must precede either child')
        child = Child(video)
        self.children.append(child)
        return child

    def cleanup(self):
        if self.manager.stage is not None:
            self.manager.stage.close_inputs()
        for child in self.children:
            child.close()

    def permit(self, request, uid, instance):
        return S.StagePermit({'v': 1, 'run': request['request_id'], 'instance': instance,
                              'boot': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                              'control_generation': 'd' * 32, 'own_epoch': 'e' * 32,
                              'ind_seq': 1, 'state': 'mic-listening',
                              'first_frame_deadline_ns': int((self.now + 2) * 1e9),
                              'deadline_ns': int((self.now + 6) * 1e9)})

    def enable_fixture_provider(self):
        # Exercises the manager below the authority boundary; production has neither provider.
        self.manager.stage_authorize = self.permit
        self.manager.stage_restore = lambda _: None

    def test_production_entry_is_unavailable_and_a_ready_flag_is_not_authority(self):
        with self.assertRaisesRegex(M.Refused, 'app_stage_unavailable'):
            self.manager.handle({**self.request, 'ready': True}, 0)
        self.assertFalse(self.children)
        self.enable_fixture_provider()
        with self.assertRaisesRegex(M.Refused, 'privileged'):
            self.manager.handle(self.request, 1000)
        self.manager.stage_authorize = lambda *_: True
        with self.assertRaisesRegex(M.Refused, 'did not issue a permit'):
            self.manager.handle(self.request, 0)
        self.assertFalse(self.children)

    def test_actual_sealed_bytes_and_atlas_are_bound_not_reopened_paths(self):
        self.enable_fixture_provider()
        self.manager.handle(self.request, 0)
        pair = self.manager.stage
        before = os.pread(pair.inputs['video'], 1000, 0)
        self.video.write_bytes(b'changed-after-spawn')
        self.assertEqual(os.pread(pair.inputs['video'], 1000, 0), before)
        self.assertEqual(fcntl.fcntl(pair.inputs['video'], fcntl.F_GET_SEALS) & S.SEALS, S.SEALS)
        self.assertEqual(self.manager.status()['path'], 'stage')
        self.assertFalse(pair.audio_started)

    def test_changed_input_or_atlas_refuses_before_spawn(self):
        self.enable_fixture_provider()
        self.video.write_bytes(b'tampered')
        with self.assertRaisesRegex(M.Refused, 'sha256'):
            self.manager.handle(self.request, 0)
        self.assertFalse(self.children)
        self.request['video']['sha256'] = hashlib.sha256(self.video.read_bytes()).hexdigest()
        self.atlas.write_bytes(b'x' * S.ATLAS_BYTES)
        with self.assertRaisesRegex(M.Refused, 'sha256'):
            self.manager.handle(self.request, 0)
        self.assertFalse(self.children)

    def test_stale_run_fences_do_not_touch_current_pair(self):
        self.enable_fixture_provider()
        self.manager.handle(self.request, 0)
        pair = self.manager.stage
        with self.assertRaisesRegex(M.Refused, 'not current'):
            self.manager.stop('app-' + 'f' * 32, self.manager.instance)
        with self.assertRaisesRegex(M.Refused, 'not current'):
            self.manager.renew(self.request['request_id'], 'f' * 16, 3)
        self.assertEqual(pair.phase, 'starting')
        self.assertFalse(pair.video.signals)

    def test_start_retries_do_not_spawn_twice_and_different_arguments_refuse(self):
        self.enable_fixture_provider()
        first = self.manager.handle(self.request, 0)
        self.assertEqual(self.manager.handle(self.request, 0), first)
        self.assertEqual(len(self.children), 1)
        with self.assertRaisesRegex(M.Refused, 'different arguments'):
            self.manager.handle({**self.request, 'lease_s': 4}, 0)
        self.assertEqual(len(self.children), 1)

    def test_native_retirement_still_needs_fresh_platform_paint(self):
        self.enable_fixture_provider()
        self.manager.handle(self.request, 0)
        pair = self.manager.stage
        pair.video.emit({'t': 'progress', **pair.binding(), 'pseq': 1, 'pts_ns': int(self.now * 1e9),
                         'presented': 1, 'ind_seq': pair.current_seq, 'state': pair.current_kind})
        self.manager.poll()
        with self.assertRaisesRegex(M.Refused, 'privileged'):
            self.manager.handle({'op': 'renew', 'expect_request_id': self.request['request_id'],
                                 'expect_instance': self.manager.instance, 'lease_s': 3}, 1000)
        pair.video.emit({'t': 'exit', **pair.binding(), 'reason': 'eos', 'error': 0, 'presented': 1})
        pair.video.emit({'t': 'retired', **pair.binding(), 'software_restored': True})
        pair.video.finish(0)
        pair.audio.finish(0)
        self.manager.poll()
        self.assertEqual(self.manager.status()['stage']['phase'], 'restoring')
        self.assertTrue((self.root / 'active').exists())
        with self.assertRaises(M.Refused):
            self.manager.start('other', 'app_boo_sound', 3, 3, '0' * 64)
        self.manager.stage_restore = lambda _: True
        self.manager.poll()
        self.assertIsNotNone(self.manager.stage, 'a boolean is not platform paint proof')
        self.manager.stage_restore = lambda config: S.RestorationProof(config, 'f' * 32, int(self.now * 1e9))
        self.manager.poll()
        self.assertEqual(self.manager.status()['state'], 'idle')
        self.assertEqual(self.manager.last['result'], 'done')
        self.assertFalse((self.root / 'active').exists())
class ExistingAppAudio(unittest.TestCase):
    def test_only_app_audio_gets_the_parent_death_setup(self):
        manager = M.Manager(state=None, active=None, indeterminate=None)
        with mock.patch.object(M.subprocess, 'Popen', return_value=object()) as popen:
            manager.asset = 'image-chime'
            manager._spawn('audio', '/image/chime.wav')
            self.assertNotIn('preexec_fn', popen.call_args.kwargs)
            manager.asset = 'app_boo_sound'
            with mock.patch.object(S, 'spawn_boundary') as boundary:
                manager._spawn('audio', '/proc/self/fd/9')
                boundary.assert_called_once_with(M.APLAY)
            self.assertTrue(callable(popen.call_args.kwargs['preexec_fn']))

    def test_existing_app_audio_stops_when_its_real_manager_dies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio, marker = root / 'audio', root / 'started.json'
            audio.write_text('''#!/usr/bin/python3
import ctypes,fcntl,json,os,pathlib,sys,time
p=ctypes.c_int();assert ctypes.CDLL(None).prctl(2,ctypes.byref(p),0,0,0)==0 and p.value==15
fd=int(sys.argv[-1].rsplit('/',1)[-1]);assert fcntl.fcntl(fd,fcntl.F_GET_SEALS)&15==15
assert os.pread(fd,100,0)==b'admitted-wav'
pathlib.Path(__file__).with_name('started.json').write_text(json.dumps({'pid':os.getpid(),'pdeathsig':p.value}))
time.sleep(20)
''')
            audio.chmod(0o755)
            driver = '''import importlib.machinery,importlib.util,os,pathlib,sys,time
l=importlib.machinery.SourceFileLoader('manager',sys.argv[1]);m=importlib.util.module_from_spec(importlib.util.spec_from_loader(l.name,l));l.exec_module(m);m.APLAY=sys.argv[2]
r=pathlib.Path(sys.argv[3]);x=m.Manager(state=None,active=r/'active',indeterminate=None);x.asset='app_boo_sound';x.request='app-audio-test';x.held=m.STAGE.sealed(b'admitted-wav');x._launch('audio','/proc/self/fd/%d'%x.held)
end=time.monotonic()+2
while not (r/'started.json').exists() and time.monotonic()<end:time.sleep(.01)
assert (r/'started.json').exists();os._exit(0)
'''
            result = subprocess.run([sys.executable, '-I', '-c', driver,
                                     str(ROOT / 'services/lumenos-media/lumenos-media'), str(audio), str(root)],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((root / 'active').exists(), 'manager death must not erase its unconfirmed latch')
            info = json.loads(marker.read_text())
            self.assertEqual(info['pdeathsig'], signal.SIGTERM)
            def running():
                try:
                    return Path('/proc/%d/stat' % info['pid']).read_text().split(') ', 1)[1][0] not in ('Z', 'X')
                except FileNotFoundError:
                    return False
            try:
                end = time.monotonic() + 2
                while running() and time.monotonic() < end:
                    time.sleep(.01)
                self.assertFalse(running(), 'an app sound must not outlive its custody manager')
            finally:
                if running():
                    os.kill(info['pid'], signal.SIGKILL)

    def test_threaded_app_audio_refuses_before_any_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / 'audio'
            executable.write_text('#!/bin/sh\nexit 0\n')
            executable.chmod(0o755)
            manager = M.Manager(state=None, active=None, indeterminate=None)
            manager.asset = 'app_boo_sound'
            event = threading.Event()
            thread = threading.Thread(target=event.wait)
            thread.start()
            try:
                with mock.patch.object(M, 'APLAY', str(executable)), mock.patch.object(M.subprocess, 'Popen') as popen:
                    with self.assertRaisesRegex(S.StageError, 'single-threaded'):
                        manager._launch('audio', '/proc/self/fd/9')
                    popen.assert_not_called()
            finally:
                event.set()
                thread.join()


class LocalStop(unittest.TestCase):
    def packets(self, data, gid=None, ancillary=()):
        left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        class Owner:
            count = 0
            def local_stop(self):
                self.count += 1
                return True
        owner = Owner()
        left.sendmsg([data], ancillary)
        return M.local_stop_packet(right, owner, os.getgid() if gid is None else gid), owner.count

    def test_one_byte_and_input_primary_gid_only(self):
        self.assertEqual(self.packets(b'S'), (True, 1))
        for raw in (b'', b'SS', b'S\n', b'X', b'S' * 5000):
            self.assertEqual(self.packets(raw), (False, 0))
        self.assertEqual(self.packets(b'S', os.getgid() + 1), (False, 0))

    def test_ancillary_fds_are_closed_and_never_stop(self):
        fd = os.open('/dev/null', os.O_RDONLY)
        try:
            before = len(os.listdir('/proc/self/fd'))
            self.assertEqual(self.packets(b'S', ancillary=[(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack('i', fd))]), (False, 0))
            # The two socket objects remain registered as test cleanups, not stray received fds.
            self.assertEqual(len(os.listdir('/proc/self/fd')), before + 2)
        finally:
            os.close(fd)

    def test_no_app_run_is_untouched(self):
        manager = M.Manager(state=None, active=None, indeterminate=None)
        manager.asset = 'image-demo'
        self.assertFalse(manager.local_stop())

    def test_systemd_socket_and_button_privileges_are_narrow(self):
        unit = (ROOT / 'services/lumenos-media/lumenos-media-localstop.socket').read_text()
        for text in ('ListenSequentialPacket=/run/lumenos-media-local-stop', 'SocketUser=root',
                     'SocketGroup=input', 'SocketMode=0660', 'FileDescriptorName=local-stop'):
            self.assertIn(text, unit)
        button = (ROOT / 'rootfs/overlay/etc/systemd/system/mirror-buttond.service').read_text()
        for text in ('User=nobody', 'Group=input', 'NoNewPrivileges=yes'):
            self.assertIn(text, button)

    def test_actual_named_inherited_seqpacket_listener_is_validated(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = '''import importlib.machinery,importlib.util,os,pathlib,socket,sys
l=importlib.machinery.SourceFileLoader('media',sys.argv[1]);m=importlib.util.module_from_spec(importlib.util.spec_from_loader(l.name,l));l.exec_module(m)
p=pathlib.Path(sys.argv[2])/'stop';s=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET);s.bind(str(p));s.listen(2);p.chmod(0o660)
os.dup2(s.fileno(),3)
env={'LISTEN_PID':str(os.getpid()),'LISTEN_FDS':'1','LISTEN_FDNAMES':'local-stop'}
got=m.activated_local_stop(env,p,os.getuid(),os.getgid());assert got is not None;got.close()
p.chmod(0o666)
try:m.activated_local_stop(env,p,os.getuid(),os.getgid())
except m.Refused:print('validated')
else:raise AssertionError('bad mode accepted')
s.close()
'''
            result = subprocess.run([sys.executable, '-I', '-c', code,
                                     str(ROOT / 'services/lumenos-media/lumenos-media'), tmp],
                                    text=True, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), 'validated')


if __name__ == '__main__':
    unittest.main()
