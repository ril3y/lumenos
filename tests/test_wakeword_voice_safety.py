"""code-lulu HOLD review (control 6642687, daemon cf03a9e, UI c7b6767), daemon side:

- the wake sound is the approved, attributed freedesktop asset, never synthesized, validated and
  played through a bounded aplay whose lifetime is covered by a confirmed voice modal;
- superseded voice sessions never send states, heartbeats, levels or bridge outcomes;
- normal listening re-arms with a fresh short lease when control revokes it (display asleep,
  renderer gone), and the microphone is open only under a held lease.

No audio is played: every player here is a fake process object. Needs numpy only."""
import hashlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

from wakeword_support import HAVE_NUMPY, REPO, SERVICE, load_tool

if HAVE_NUMPY:
    import numpy as np
    from lumenos_wakeword import config as C
    from lumenos_wakeword import daemon as D
    from lumenos_wakeword import net as N
    from lumenos_wakeword import voice as VO
    from lumenos_wakeword.audio import wav_bytes
    from lumenos_wakeword.indicator import IndicatorUnavailable
    from lumenos_wakeword.voice import Playback, VoiceChannel, VoiceSession, WakeSound
    from test_wakeword_voice import FakeEngine, FakeIndicator

CHIME = REPO / 'services/lumenos-media/assets/chime.wav'
REAL_RUN_ARMED = D.WakeWordService.run_armed if HAVE_NUMPY else None
RID_A, RID_B = 'a' * 16, 'b' * 16


def silent_wav(seconds, rate=16000, channels=1):
    """A header plus zeros: only for refusal tests (too long). Never played."""
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(int(seconds * rate) * 2 * channels))
    return out.getvalue()


class FakeProc:
    """Stands in for the aplay child. mode: 'exits' (ends after run_s), 'term' (runs until
    SIGTERM), 'hang' (ignores SIGTERM, dies on SIGKILL)."""

    def __init__(self, mode='exits', run_s=0.05):
        self.mode, self.run_s = mode, run_s
        self.started = time.monotonic()
        self.code = None
        self.signals = []
        self.cond = threading.Condition()
        self.pid = 4242
        self.written = bytearray()
        proc = self

        class Stdin:
            closed = False

            def write(self, data):
                proc.written += data

            def close(self):
                self.closed = True
        self.stdin = Stdin()

    def _update(self):
        if self.code is None and self.mode == 'exits' and time.monotonic() - self.started >= self.run_s:
            self.code = 0

    def poll(self):
        with self.cond:
            self._update()
            return self.code

    def wait(self, timeout=None):
        import subprocess
        end = time.monotonic() + (timeout if timeout is not None else 3600)
        with self.cond:
            while True:
                self._update()
                if self.code is not None:
                    return self.code
                left = end - time.monotonic()
                if left <= 0:
                    raise subprocess.TimeoutExpired('aplay', timeout)
                self.cond.wait(min(left, 0.01))

    def terminate(self):
        with self.cond:
            self.signals.append('TERM')
            if self.mode != 'hang' and self.code is None:
                self.code = -15
            self.cond.notify_all()

    def kill(self):
        with self.cond:
            self.signals.append('KILL')
            if self.code is None:
                self.code = -9
            self.cond.notify_all()


class FakePopen:
    def __init__(self, mode='exits', run_s=0.05):
        self.mode, self.run_s, self.calls, self.procs = mode, run_s, [], []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        proc = FakeProc(self.mode, self.run_s)
        self.procs.append(proc)
        return proc


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class WakeSoundAssetTests(unittest.TestCase):
    def test_no_synthesized_sound_in_the_daemon(self):
        self.assertFalse(hasattr(VO, 'chime_wav'))
        self.assertFalse(hasattr(VO, 'make_player'))
        source = (SERVICE / 'lumenos_wakeword/voice.py').read_text()
        for generator in ('np.sin', 'math.sin', 'np.cos', 'writeframes'):
            self.assertNotIn(generator, source, generator)

    def test_the_shipped_asset_is_the_attributed_freedesktop_sound(self):
        data = CHIME.read_bytes()
        duration, channels, rate = VO.validate_wav(data)
        self.assertLessEqual(duration, VO.SOUND_MAX_S)
        self.assertGreater(duration, 0.5)
        manifest = json.loads((CHIME.parent / 'manifest.json').read_text())['files']['chime.wav']
        self.assertEqual(manifest['license'], 'CC-BY-3.0')
        self.assertEqual(manifest['source_package'], 'sound-theme-freedesktop')
        self.assertEqual(hashlib.sha256(data).hexdigest(), manifest['sha256'])
        credits = (CHIME.parent / 'CREDITS.txt').read_text()
        self.assertIn('Boulanger', credits)
        self.assertTrue((REPO / 'licenses/sound-theme-freedesktop-0.8/CC-BY-3.0.txt').is_file())

    def test_the_image_installs_it_where_the_daemon_reads_it(self):
        prep = load_tool('prepare_web_kiosk_for_voice', REPO / 'image/prepare-web-kiosk.py')
        files = prep.source_map()
        self.assertEqual(VO.SOUND_FILE, '/usr/share/lumenos/media/chime.wav')
        self.assertEqual(files['usr/share/lumenos/media/chime.wav'][0], 'services/lumenos-media/assets/chime.wav')
        for name in ('CREDITS.txt', 'CC-BY-3.0.txt'):
            self.assertIn('usr/share/lumenos/media/' + name, files, 'attribution installed next to the sound')

    def test_read_sound_refuses_untrusted_or_wrong_files(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'chime.wav'
            path.write_bytes(CHIME.read_bytes())
            os.chmod(path, 0o644)
            self.assertEqual(VO.read_sound(path, owner=os.getuid()), CHIME.read_bytes())
            with self.assertRaises(VO.SoundError):
                VO.read_sound(path, owner=os.getuid() + 1)
            os.chmod(path, 0o664)
            with self.assertRaises(VO.SoundError, msg='group writable'):
                VO.read_sound(path, owner=os.getuid())
            os.chmod(path, 0o644)
            link = Path(d) / 'link.wav'
            link.symlink_to(path)
            with self.assertRaises(VO.SoundError, msg='symlink'):
                VO.read_sound(link, owner=os.getuid())
            with self.assertRaises(VO.SoundError, msg='missing'):
                VO.read_sound(Path(d) / 'absent.wav', owner=os.getuid())
            for bad in (silent_wav(VO.SOUND_MAX_S + 0.5), b'RIFF' + bytes(100), bytes(VO.SOUND_MAX_BYTES + 1)):
                path.write_bytes(bad)
                with self.assertRaises(VO.SoundError):
                    VO.read_sound(path, owner=os.getuid())

    def test_player_argv_and_bytes(self):
        popen = FakePopen()
        sound = WakeSound(CHIME.read_bytes(), 'speakers', popen=popen)
        playback = sound()
        playback.thread.join(2)
        argv, kwargs = popen.calls[0]
        self.assertEqual(argv, ['/usr/bin/aplay', '-q', '-D', 'speakers', '-t', 'wav', '-'])
        self.assertEqual(kwargs['env'], {'PATH': '/usr/bin:/bin', 'LANG': 'C'})
        self.assertEqual(bytes(popen.procs[0].written), CHIME.read_bytes())
        self.assertFalse(playback.alive())
        self.assertGreaterEqual(sound.guard_ms, int(sound.duration_s * 1000) + 100)


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class BoundedPlaybackTests(unittest.TestCase):
    def test_deadline_terminates_a_player_that_does_not_end(self):
        popen = FakePopen('term')
        with mock.patch.object(VO, 'SOUND_DEADLINE_MARGIN_S', 0.05):
            start = time.monotonic()
            playback = Playback(['aplay'], b'x', 0.05, popen=popen)
            self.assertTrue(playback.done.wait(2))
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual(popen.procs[0].signals, ['TERM'])

    def test_stop_escalates_to_kill_and_reaps(self):
        popen = FakePopen('hang')
        playback = Playback(['aplay'], b'x', 1.0, popen=popen)
        start = time.monotonic()
        playback.stop('test')
        self.assertLess(time.monotonic() - start, VO.SOUND_TERM_WAIT_S + VO.SOUND_KILL_WAIT_S + 0.5)
        self.assertEqual(popen.procs[0].signals, ['TERM', 'KILL'])
        self.assertTrue(playback.killed)
        self.assertFalse(playback.alive())
        playback.stop('again')                 # idempotent
        self.assertEqual(popen.procs[0].signals, ['TERM', 'KILL'])


SILENT_CHILD = 'import time; time.sleep(60)'                # never reads stdin, no audio
TERM_IGNORING_CHILD = ('import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); '
                       'sys.stdout.write("ready"); sys.stdout.flush(); time.sleep(60)')


def real_popen(**extra):
    """subprocess.Popen whose stdout is the parent's /dev/null as Playback asks, with optional
    overrides; returns (popen, procs) so the test can always reap the child."""
    import subprocess
    procs = []

    def popen(argv, **kwargs):
        kwargs.update(extra)
        proc = subprocess.Popen(argv, **kwargs)
        procs.append(proc)
        return proc
    return popen, procs


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class RealPipePlaybackTests(unittest.TestCase):
    """Real children and real pipes (no audio device, no audio data): Codex re-review P1."""

    def reap(self, procs):
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(5)

    def test_full_pipe_cannot_hold_the_deadline(self):
        import sys
        popen, procs = real_popen()
        self.addCleanup(self.reap, procs)
        with mock.patch.object(VO, 'SOUND_DEADLINE_MARGIN_S', 0.2):
            start = time.monotonic()
            playback = Playback([sys.executable, '-c', SILENT_CHILD], b'x' * (4 << 20), 0.01, popen=popen)
            self.assertTrue(playback.done.wait(VO.SOUND_TERM_WAIT_S + VO.SOUND_KILL_WAIT_S + 1.5))
        self.assertLess(time.monotonic() - start, 0.2 + VO.SOUND_TERM_WAIT_S + VO.SOUND_KILL_WAIT_S + 1.0)
        self.assertIsNotNone(procs[0].poll())
        playback.thread.join(2)
        self.assertFalse(playback.thread.is_alive())
        self.assertTrue(procs[0].stdin.closed)

    def test_stop_never_waits_on_a_blocked_pipe(self):
        import sys
        popen, procs = real_popen()
        self.addCleanup(self.reap, procs)
        playback = Playback([sys.executable, '-c', SILENT_CHILD], b'x' * (4 << 20), 30.0, popen=popen)
        time.sleep(0.2)                                     # the pipe is full now
        stoppers = [threading.Thread(target=playback.stop, args=('test %d' % i,)) for i in range(3)]
        start = time.monotonic()
        for t in stoppers:
            t.start()
        for t in stoppers:
            t.join(VO.SOUND_TERM_WAIT_S + VO.SOUND_KILL_WAIT_S + 1.0)
            self.assertFalse(t.is_alive(), 'stop() blocked')
        self.assertLess(time.monotonic() - start, VO.SOUND_TERM_WAIT_S + VO.SOUND_KILL_WAIT_S + 1.0)
        self.assertTrue(playback.done.is_set())
        self.assertFalse(playback.alive())
        playback.thread.join(2)
        self.assertFalse(playback.thread.is_alive())

    def test_term_ignoring_child_is_killed_and_reaped(self):
        import subprocess
        import sys
        popen, procs = real_popen(stdout=subprocess.PIPE)
        self.addCleanup(self.reap, procs)
        playback = Playback([sys.executable, '-c', TERM_IGNORING_CHILD], b'x' * (4 << 20), 30.0, popen=popen)
        self.addCleanup(lambda: procs[0].stdout.close())
        self.assertEqual(procs[0].stdout.read(5), b'ready')  # SIGTERM is ignored from here on
        playback.stop('test')
        self.assertTrue(playback.killed)
        self.assertEqual(procs[0].poll(), -9)
        self.assertTrue(playback.done.is_set())

    def test_partial_writes_deliver_every_byte_to_a_reader(self):
        import subprocess
        import sys
        reader = 'import sys; data = sys.stdin.buffer.read(); sys.stdout.write(str(len(data)))'
        popen, procs = real_popen(stdout=subprocess.PIPE)
        self.addCleanup(self.reap, procs)
        payload = b'y' * (1 << 20)                          # far above one pipe buffer
        playback = Playback([sys.executable, '-c', reader], payload, 5.0, popen=popen)
        self.assertTrue(playback.done.wait(8))
        self.addCleanup(lambda: procs[0].stdout.close())
        self.assertEqual(procs[0].stdout.read(), str(len(payload)).encode())
        self.assertFalse(playback.killed)

    def test_not_reaped_is_never_reported_as_done(self):
        popen = FakePopen('hang')
        playback = Playback(['aplay'], b'x', 30.0, popen=popen)
        proc = popen.procs[0]
        proc.kill = lambda: proc.signals.append('KILL')      # SIGKILL "fails": child stays
        with mock.patch.object(VO, 'SOUND_TERM_WAIT_S', 0.05), mock.patch.object(VO, 'SOUND_KILL_WAIT_S', 0.05):
            playback.stop('test')
        self.assertFalse(playback.done.is_set())
        self.assertTrue(playback.alive())
        proc.code = -9                                       # finally gone
        self.assertFalse(playback.alive())


class BlockingClient:
    """An indicator client whose voice() RPC blocks until released; records calls."""

    def __init__(self):
        self.calls = []
        self.started = threading.Event()
        self.release = threading.Event()

    def voice(self, state, request_id, **kwargs):
        self.calls.append(state)
        self.started.set()
        if not self.release.wait(5):
            raise AssertionError('never released')


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class TerminalCloseTests(unittest.TestCase):
    """close() is terminal: queued work, late RPC results and sound startup after it never act."""

    def setUp(self):
        self.sounds = []

        def sound():
            self.sounds.append(time.monotonic())
            return FakePlayback([])
        self.sound = sound

    def test_close_during_wake_rpc_starts_no_sound(self):
        client = BlockingClient()
        channel = VoiceChannel(client, sound=self.sound)
        session = channel.begin('a' * 16, None, 30)
        self.assertTrue(client.started.wait(2))
        channel.close()
        closed_at = time.monotonic()
        client.release.set()
        channel.thread.join(3)
        self.assertFalse(channel.thread.is_alive())
        self.assertEqual(self.sounds, [])
        self.assertTrue(session.decided.is_set())
        self.assertFalse(session.wait_visible(0))
        self.assertEqual(client.calls, ['wake'])            # no listening after close
        self.assertIsNone(channel.playing)
        self.assertGreater(time.monotonic(), closed_at)

    def test_close_between_rpc_success_and_sound_ownership(self):
        client = BlockingClient()
        client.release.set()
        channel = VoiceChannel(client, sound=self.sound, threaded=False)
        real_live = channel._live

        def live_then_close(session):
            ok = real_live(session)
            channel.close()                                 # close lands right after the check
            return ok
        channel._live = live_then_close
        session = channel.begin('b' * 16, None, 30)
        self.assertEqual(self.sounds, [])
        self.assertFalse(session.visible)
        self.assertIsNone(channel.playing)

    def test_queued_wakes_are_discarded(self):
        client = BlockingClient()
        channel = VoiceChannel(client, sound=self.sound)
        first = channel.begin('c' * 16, None, 30)
        self.assertTrue(client.started.wait(2))
        queued = [channel.begin(ch * 16, None, 30) for ch in 'de']
        channel.close()
        client.release.set()
        channel.thread.join(3)
        self.assertEqual(self.sounds, [])
        self.assertEqual(client.calls, ['wake'])
        for session in [first] + queued:
            self.assertFalse(session.wait_visible(0.5))

    def test_begin_and_state_after_close_do_nothing(self):
        client = BlockingClient()
        client.release.set()
        channel = VoiceChannel(client, sound=self.sound)
        channel.close()
        channel.thread.join(3)
        session = channel.begin('f' * 16, None, 30)
        channel.state(session, 'thinking')
        channel.level(session, 0.5)
        self.assertTrue(session.decided.is_set())
        self.assertFalse(session.visible)
        self.assertEqual((client.calls, self.sounds), ([], []))

    def test_close_while_playback_starts_stops_it(self):
        client = BlockingClient()
        client.release.set()
        started = threading.Event()
        proceed = threading.Event()
        playbacks = []

        def slow_sound():
            started.set()
            proceed.wait(2)
            playback = FakePlayback([])
            playbacks.append(playback)
            return playback
        channel = VoiceChannel(client, sound=slow_sound)
        channel.begin('g' * 16, None, 30)
        self.assertTrue(started.wait(2))
        closer = threading.Thread(target=channel.close)
        closer.start()
        time.sleep(0.1)
        self.assertTrue(closer.is_alive(), 'close must wait for the starting sound to be owned')
        proceed.set()
        closer.join(3)
        self.assertFalse(closer.is_alive())
        calls_at_close = len(client.calls)
        self.assertEqual(len(playbacks), 1)
        self.assertFalse(playbacks[0].running)               # stopped before close returned
        channel.thread.join(3)
        # A listening RPC may already have been in flight while close ran; none starts after.
        self.assertEqual(len(client.calls), calls_at_close)
        self.assertIsNone(channel.playing)


class FakePlayback:
    def __init__(self, log):
        self.log, self.running, self.stops = log, True, []

    def alive(self):
        return self.running

    def stop(self, reason='stopped'):
        if self.running:
            self.log.append(('sound-stop', reason))
        self.running = False
        self.stops.append(reason)


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class SoundLifetimeTests(unittest.TestCase):
    """The visible modal is confirmed for the sound's whole lifetime, including cancel/disable."""

    def setUp(self):
        self.log = []
        self.now = [0.0]
        self.verdict = {'listening': True}

        def reply(req):
            ok = self.verdict.get(req['state'], True)
            return {'ok': True, 'visible': True} if ok else {'ok': False, 'error': 'indicator_not_visible'}
        self.ind = FakeIndicator(reply)
        self.addCleanup(self.ind.close)
        self.ind.log = self.log
        self.playbacks = []

        def sound():
            self.log.append(('sound-start', None))
            playback = FakePlayback(self.log)
            self.playbacks.append(playback)
            return playback
        self.channel = VoiceChannel(self.ind.client(), sound=sound, clock=lambda: self.now[0], threaded=False)

    def test_sound_only_after_visible_wake_and_reconfirmed_while_playing(self):
        session = self.channel.begin(RID_A, None, 30)
        self.assertEqual(self.log[:3], [('voice', 'wake'), ('sound-start', None), ('voice', 'listening')])
        before = len(self.ind.requests)
        for _ in range(4):
            self.now[0] += VO.SOUND_CONFIRM_S
            self.channel._confirm_sound()
        self.assertEqual(len(self.ind.requests) - before, 4, 'listening re-confirmed every SOUND_CONFIRM_S')
        self.assertTrue(self.playbacks[0].alive())
        self.verdict['listening'] = False
        self.now[0] += VO.SOUND_CONFIRM_S
        self.channel._confirm_sound()
        self.assertFalse(self.playbacks[0].alive(), 'modal not confirmed: sound stopped')
        self.assertTrue(session.lost, 'and capture stops')

    def test_refused_wake_plays_nothing(self):
        self.verdict['wake'] = False
        self.channel.begin(RID_A, None, 30)
        self.assertEqual(self.playbacks, [])
        self.assertEqual(self.log, [('voice', 'wake')])

    def test_any_other_state_stops_the_sound_before_it_is_sent(self):
        for state in ('thinking', 'error', 'answered', 'idle'):
            with self.subTest(state):
                self.log.clear()
                session = self.channel.begin(RID_A if state != 'error' else RID_B, None, 30)
                self.channel.state(session, state)
                stop = self.log.index(next(e for e in self.log if e[0] == 'sound-stop'))
                self.assertLess(stop, self.log.index(('voice', state)))

    def test_close_and_newer_wake_stop_the_sound(self):
        self.channel.begin(RID_A, None, 30)
        self.channel.begin(RID_B, None, 30)
        self.assertEqual(self.playbacks[0].stops[:1], ['newer wake'])
        self.channel.close()
        self.assertFalse(self.playbacks[1].alive(), 'voice disabled / service stop')

    def test_listening_refused_by_level_update_stops_the_sound(self):
        session = self.channel.begin(RID_A, None, 30)
        self.verdict['listening'] = False
        self.now[0] += 1
        self.channel.level(session, 0.5)
        self.assertFalse(self.playbacks[0].alive())
        self.assertTrue(session.lost)

    def test_sound_guard_covers_the_real_sound(self):
        sound = WakeSound(CHIME.read_bytes(), 'speakers', popen=FakePopen())
        channel = VoiceChannel(self.ind.client(), sound=sound, sound_guard_ms=700, threaded=False)
        self.assertGreaterEqual(channel.sound_guard_ms, sound.duration_s * 1000)


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class SupersededSessionTests(unittest.TestCase):
    def setUp(self):
        self.now = [0.0]
        self.ind = FakeIndicator()
        self.addCleanup(self.ind.close)
        self.channel = VoiceChannel(self.ind.client(), clock=lambda: self.now[0], threaded=False)

    def sent(self):
        return [(r['state'], r['request_id']) for r in self.ind.requests]

    def test_old_session_states_never_reach_control(self):
        a = self.channel.begin(RID_A, None, 30)
        self.channel.state(a, 'thinking')
        b = self.channel.begin(RID_B, None, 30)
        mark = len(self.ind.requests)
        for state in ('answered', 'error', 'listening', 'thinking', 'idle'):
            self.channel.state(a, state, 'late')
        self.assertEqual(self.ind.requests[mark:], [], 'delayed old states dropped')
        self.assertEqual([s for s, _ in self.channel.dropped], ['answered', 'error', 'listening', 'thinking', 'idle'])
        self.assertIs(self.channel.current, b)
        # Old session's heartbeat and levels are never sent either.
        a.state, a.visible = 'listening', True
        self.channel.pending_level = (a, 0.5)
        self.now[0] += 10
        self.channel._maybe_level()
        self.channel._heartbeat()
        self.assertTrue(all(rid == RID_B for _, rid in self.sent()[mark:]))

    def test_duplicates_of_the_current_session_are_sent(self):
        a = self.channel.begin(RID_A, None, 30)
        self.channel.state(a, 'thinking')
        self.channel.state(a, 'thinking')
        self.assertEqual(self.sent()[-2:], [('thinking', RID_A), ('thinking', RID_A)])

    def test_a_superseded_bridge_reply_cannot_close_the_newer_request(self):
        cfg = C.validate({'request': {'vad': 'energy'}, 'bridge': {'url': 'https://192.168.1.10/u'}})
        bridge = N.BridgeClient(cfg['bridge'])
        bridge.poster = lambda url, body, headers, **k: (200, json.dumps({
            'status': 'answered', 'request_id': headers['X-Lumen-Request-Id'], 'transcript': 'old', 'reason': None}).encode())
        service = D.WakeWordService(cfg, FakeEngine(()), N.LogNotifier(), bridge, threaded=False, voice=self.channel)
        a = self.channel.begin(RID_A, None, 30)
        b = self.channel.begin(RID_B, None, 30)
        mark = len(self.ind.requests)
        service._deliver(wav_bytes(np.zeros(16000, dtype=np.int16)), RID_A, 0.9, a)
        self.assertIn(('bridge', 'answered'), service.events)
        self.assertEqual(self.ind.requests[mark:], [], "A's answer never reaches control")
        self.assertIs(self.channel.current, b)


class ArmedLease:
    def __init__(self, log, name):
        self.log, self.name, self.ok, self.callbacks, self.released = log, name, True, [], False

    def valid(self):
        return self.ok and not self.released

    def add_on_lost(self, callback):
        self.callbacks.append(callback)

    def lose(self):
        self.ok = False
        for callback in self.callbacks:
            callback()

    def release(self):
        if not self.released:
            self.log.append(('release', self.name))
        self.released = True


class ArmedCapture:
    def __init__(self, log, lease, frames=5):
        self.log, self.lease, self.frames_left, self.closed = log, lease, frames, None
        log.append(('open', lease.name, lease.valid()))

    def frames(self, cancel=None):
        from lumenos_wakeword.audio import CaptureStopped
        while self.frames_left:
            if self.closed:
                raise CaptureStopped(self.closed)
            reason = cancel() if cancel else None
            if reason:
                self.close(reason)
                raise CaptureStopped(reason)
            self.frames_left -= 1
            yield np.zeros(1280, dtype=np.int16)

    def close(self, reason='closed'):
        if self.closed is None:
            self.log.append(('close', self.lease.name, reason))
            self.closed = reason


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class ArmedListeningTests(unittest.TestCase):
    """Short grants + revocation: the daemon stops capture on loss and re-arms with a NEW lease
    and a NEW capture once the glyph can be shown again (no exit/restart churn while dark)."""

    def service(self):
        cfg = C.validate({'request': {'vad': 'energy'}})
        return D.WakeWordService(cfg, FakeEngine(()), N.LogNotifier(), N.BridgeClient(cfg['bridge']), threaded=False)

    def test_waits_while_not_visible_and_opens_the_mic_only_under_a_lease(self):
        log, service, attempts = [], self.service(), []
        replies = [IndicatorUnavailable('indicator refused: indicator_not_visible')] * 2

        def acquire():
            attempts.append(len(attempts))
            if replies:
                raise replies.pop(0)
            lease = ArmedLease(log, 'L%d' % len(attempts))
            if len(attempts) > 3:
                service.stopping.set()
            return lease
        sleeps = []
        service.run_armed(lambda: ArmedCapture(log, service.required_lease), acquire, sleep=sleeps.append)
        self.assertEqual(service.events[:2], [('armed', 'waiting'), ('armed', 'waiting')])
        opens = [e for e in log if e[0] == 'open']
        self.assertTrue(opens and all(e[2] for e in opens), 'the microphone opened only under a valid lease')

    def test_loss_closes_capture_then_rearms_with_a_new_lease(self):
        log, service, leases = [], self.service(), []

        def acquire():
            if len(leases) == 2:
                service.stopping.set()
                raise IndicatorUnavailable('indicator refused: indicator_not_visible')
            lease = ArmedLease(log, 'L%d' % len(leases))
            leases.append(lease)
            return lease

        class LosingCapture(ArmedCapture):
            def frames(inner, cancel=None):
                for i, frame in enumerate(ArmedCapture.frames(inner, cancel)):
                    if i == 2 and inner.lease.name == 'L0':
                        inner.lease.lose()          # control revoked it (asleep/renderer gone)
                    yield frame
        service.run_armed(lambda: LosingCapture(log, service.required_lease, frames=50), acquire, sleep=lambda s: None)
        self.assertEqual(log[0], ('open', 'L0', True))
        self.assertEqual(log[1][:2], ('close', 'L0'))
        self.assertIn(('release', 'L0'), log)
        self.assertLess(log.index(('release', 'L0')), log.index(('open', 'L1', True)), 'a NEW lease before a NEW capture')
        self.assertIn(('armed', 'lost'), service.events)

    def test_adapter_failure_is_not_waited_out(self):
        service = self.service()

        def acquire():
            raise IndicatorUnavailable('indicator adapter unavailable at /run/x: FileNotFoundError')
        with self.assertRaises(IndicatorUnavailable):
            service.run_armed(lambda: None, acquire, sleep=lambda s: None)
        self.assertTrue(service.stopping.is_set())

    def test_main_waits_for_the_display_instead_of_exiting(self):
        import getpass
        with tempfile.TemporaryDirectory() as d:
            cfg = json.loads((SERVICE / 'wakeword.example.json').read_text())
            cfg['indicator'] = {'socket': str(Path(d) / 'ind.sock'), 'peer_user': getpass.getuser()}
            cfg['voice'] = {'enabled': True, 'sound': False, 'sound_device': 'speakers'}
            path = Path(d) / 'wakeword.json'
            path.write_text(json.dumps(cfg))
            tries, opened = [], []

            class Refusing:
                def __init__(self, *a, **k):
                    pass

                def acquire(self):
                    tries.append(1)
                    if len(tries) >= 3:
                        raise IndicatorUnavailable('indicator adapter unavailable at x: ConnectionRefusedError')
                    raise IndicatorUnavailable('indicator refused: indicator_not_visible')

            def no_capture(*a, **k):
                opened.append(1)
                raise AssertionError('microphone opened without a lease')
            with mock.patch.object(D.WakeWordEngine, 'from_config', return_value=object()), \
                    mock.patch.object(D, 'Lease', Refusing), mock.patch.object(D, 'ProcessCapture', no_capture), \
                    mock.patch.object(D.WakeWordService, 'run_armed',
                                      lambda self, open_capture, acquire, **k: REAL_RUN_ARMED(self, open_capture, acquire, rearm_s=0.01)):
                self.assertEqual(D.main(['--config', str(path)]), 3, 'gives up only when the adapter itself fails')
            self.assertEqual((len(tries), opened), (3, []), 'waited (not exited) while the glyph could not be shown')

    def test_request_in_progress_is_closed_on_loss(self):
        log, service = [], self.service()
        ind = FakeIndicator()
        self.addCleanup(ind.close)
        service.voice = VoiceChannel(ind.client(), threaded=False)
        session = service.voice.begin(RID_A, None, 30)
        service.session = session
        lease = ArmedLease(log, 'L0')
        service.required_lease = lease
        capture = ArmedCapture(log, lease)
        lease.lose()
        with self.assertRaises(IndicatorUnavailable):
            service.listen_once(capture)
        self.assertEqual(ind.requests[-1]['state'], 'idle')
        self.assertTrue(capture.closed)


if __name__ == '__main__':
    unittest.main()
