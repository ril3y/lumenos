"""Voice modal states for the Mirror (voice-first-class contract, sections 2 and 7) and the wake sound.

The daemon tells control what the voice request is doing over the indicator socket (op
"voice"): wake -> listening (with input level, <= 10 updates/s) -> thinking -> answered |
error | idle. Control shows the voice modal and answers visible:true only while the display is
known awake and the renderer ACKed that exact state and request id.

Riley's rule: no sound without a visible message. The wake sound plays only after the wake
state came back visible:true, and the modal stays confirmed for the sound's whole lifetime: while
it plays the voice thread re-confirms "listening" every SOUND_CONFIRM_S, and a refusal, any other
state, a newer wake, lease loss, service stop or voice disable stops the sound (bounded: SIGTERM,
SIGKILL, reaped) before anything else is sent. A wake that is not confirmed visible drops the
request: no sound, and the audio buffered since detection is zeroed and never sent.

The sound is not generated here. It is the approved, attributed freedesktop "complete" sound
(sound-theme-freedesktop 0.8, CC-BY-3.0, Dr. Richard Boulanger et al) that the image installs as
/usr/share/lumenos/media/chime.wav with its CREDITS.txt and CC-BY-3.0.txt (source:
services/lumenos-media/assets/). It is validated once at start and piped to aplay.

Ordering: one session is current at a time (the last wake handled). Queued states, heartbeats,
levels and bridge outcomes of any other (superseded) session are dropped, never sent.

All socket traffic runs on this module's own thread, never on the capture thread (a blocked
capture thread overflows the arecord pipe and loses audio). Every non-final state is re-sent
before a third of its ttl_s has passed, so control's dead-man timer clears the modal only if
this process stops talking.
"""
import collections
import io
import logging
import math
import os
import select
import stat
import subprocess
import threading
import time
import wave

import numpy as np

from .indicator import IndicatorUnavailable

log = logging.getLogger('lumenos-wakeword')
FINAL = ('answered', 'error', 'idle')
LEVEL_INTERVAL_S = 0.1          # contract: level updates <= 10/s
TTL = {'thinking': 30, 'answered': 5, 'error': 6, 'idle': 2}
APLAY = '/usr/bin/aplay'
SOUND_FILE = '/usr/share/lumenos/media/chime.wav'
SOUND_MAX_BYTES = 512 * 1024
SOUND_MAX_S = 2.0
SOUND_DEADLINE_MARGIN_S = 1.0   # aplay gets the sound's duration plus this, then SIGTERM
SOUND_TERM_WAIT_S = 0.5         # SIGTERM -> SIGKILL
SOUND_KILL_WAIT_S = 1.0         # SIGKILL -> reaped (logged if not)
SOUND_CONFIRM_S = 0.25          # the modal is re-confirmed this often while the sound plays


class SoundError(ValueError):
    pass


def validate_wav(data):
    """(duration_s, channels, rate) of a short PCM WAV, or SoundError."""
    if not isinstance(data, (bytes, bytearray)) or not 44 <= len(data) <= SOUND_MAX_BYTES:
        raise SoundError('wake sound must be 44..%d bytes' % SOUND_MAX_BYTES)
    try:
        with wave.open(io.BytesIO(bytes(data))) as w:
            channels, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            comp = w.getcomptype()
            body = w.readframes(frames)
    except (wave.Error, EOFError) as exc:
        raise SoundError('wake sound is not a PCM WAV: %s' % exc) from None
    if comp != 'NONE' or width != 2 or channels not in (1, 2) or not 8000 <= rate <= 48000:
        raise SoundError('wake sound must be 16-bit PCM, mono or stereo, 8-48 kHz')
    if len(body) != frames * channels * width or frames == 0:
        raise SoundError('wake sound data is truncated')
    duration = frames / rate
    if duration > SOUND_MAX_S:
        raise SoundError('wake sound is longer than %.1f s' % SOUND_MAX_S)
    return duration, channels, rate


def read_sound(path=SOUND_FILE, owner=0):
    """Bytes of the installed wake sound: a regular file (no symlink), owned by `owner`, not
    writable by group/others, bounded and a valid short PCM WAV. Read once; those exact bytes
    are what plays."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        raise SoundError('wake sound %s unavailable: %s' % (path, type(exc).__name__)) from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or (owner is not None and info.st_uid != owner):
            raise SoundError('wake sound %s must be a regular file owned by uid %s, not writable by others' % (path, owner))
        if not 0 < info.st_size <= SOUND_MAX_BYTES:
            raise SoundError('wake sound %s is too large' % path)
        data = b''
        while len(data) <= SOUND_MAX_BYTES:
            chunk = os.read(fd, SOUND_MAX_BYTES + 1 - len(data))
            if not chunk:
                break
            data += chunk
    finally:
        os.close(fd)
    validate_wav(data)
    return data


class Playback:
    """One bounded aplay run. alive() until reaped; stop() is idempotent, thread-safe and
    bounded (SIGTERM, SOUND_TERM_WAIT_S, SIGKILL, SOUND_KILL_WAIT_S).

    One monotonic deadline (duration + SOUND_DEADLINE_MARGIN_S, from start) covers delivering
    the bytes AND the child's exit: the pipe is written non-blocking with select(), so a child
    that never reads cannot hold the writer past the deadline. Only the writer thread ever
    touches stdin; stop() signals and reaps the child without waiting on the pipe, and the
    writer then closes stdin itself. done is set only once the child is really reaped."""

    WRITE_SLICE_S = 0.05            # the writer rechecks stop/deadline at least this often

    def __init__(self, argv, data, duration_s, popen=subprocess.Popen):
        self.duration_s = duration_s
        self._lock = threading.Lock()
        self._stopped = False
        self._stop_requested = threading.Event()
        self.done = threading.Event()
        self.killed = False
        self.deadline = time.monotonic() + duration_s + SOUND_DEADLINE_MARGIN_S
        self.proc = popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          close_fds=True, bufsize=0, env={'PATH': '/usr/bin:/bin', 'LANG': 'C'})
        self.thread = threading.Thread(target=self._run, args=(bytes(data),), name='wake-sound', daemon=True)
        self.thread.start()

    def _remaining(self):
        return self.deadline - time.monotonic()

    def _deliver(self, data):
        """Write data to the child's stdin before the deadline. True when all of it went in."""
        stdin = self.proc.stdin
        try:
            fd = stdin.fileno()
        except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
            fd = None
        if fd is None:                  # a test double without a real pipe
            try:
                stdin.write(data)
                return True
            except (OSError, ValueError):
                return False
        os.set_blocking(fd, False)
        view = memoryview(data)
        while view:
            if self._stop_requested.is_set():
                return False
            left = self._remaining()
            if left <= 0:
                return False
            try:
                _, writable, _ = select.select([], [fd], [], min(left, self.WRITE_SLICE_S))
            except (OSError, ValueError):
                return False
            if not writable:
                continue
            try:
                n = os.write(fd, view[:65536])
            except BlockingIOError:
                continue
            except (BrokenPipeError, OSError, ValueError):
                return False
            view = view[n:]
        return True

    def _run(self, data):
        try:
            delivered = self._deliver(data)
            try:
                self.proc.stdin.close()     # the writer owns stdin: nothing else closes it
            except (OSError, ValueError):
                pass
            if not delivered and not self._stop_requested.is_set() and self.proc.poll() is None:
                log.warning('wake sound could not be delivered before its %.1f s deadline: stopping it',
                            self.duration_s + SOUND_DEADLINE_MARGIN_S)
                self.stop('deadline')
                return
            while self.proc.poll() is None and not self._stop_requested.is_set():
                left = self._remaining()
                if left <= 0:
                    log.warning('wake sound outlived its %.1f s deadline: stopping it',
                                self.duration_s + SOUND_DEADLINE_MARGIN_S)
                    self.stop('deadline')
                    return
                try:
                    self.proc.wait(timeout=min(left, self.WRITE_SLICE_S))
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if self.proc.poll() is not None:
                self.done.set()

    def alive(self):
        if self.done.is_set():
            return False
        if self.proc.poll() is not None:
            self.done.set()
            return False
        return True

    def stop(self, reason='stopped'):
        self._stop_requested.set()      # the writer stops within WRITE_SLICE_S and closes stdin
        with self._lock:
            first, self._stopped = not self._stopped, True
        if not first:
            self.done.wait(SOUND_TERM_WAIT_S + SOUND_KILL_WAIT_S)
            return
        if self.proc.poll() is None:
            log.info('wake sound stopped (%s)', reason)
            try:
                self.proc.terminate()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=SOUND_TERM_WAIT_S)
            except subprocess.TimeoutExpired:
                self.killed = True
                try:
                    self.proc.kill()
                except OSError:
                    pass
                try:
                    self.proc.wait(timeout=SOUND_KILL_WAIT_S)
                except subprocess.TimeoutExpired:
                    log.error('wake sound player %s did not exit after SIGKILL; not reaped', self.proc.pid)
        if self.proc.poll() is not None:
            self.done.set()


class WakeSound:
    """Callable: start one bounded playback of the validated sound; returns a Playback."""

    def __init__(self, data, device, popen=subprocess.Popen):
        self.duration_s = validate_wav(data)[0]
        self.data = bytes(data)
        self.argv = [APLAY, '-q', '-D', device, '-t', 'wav', '-']
        self.popen = popen

    @property
    def guard_ms(self):
        """Speech cannot start while the sound may still reach the mic."""
        return int(math.ceil(self.duration_s * 1000)) + 100

    @classmethod
    def load(cls, device, path=SOUND_FILE, owner=0, popen=subprocess.Popen):
        return cls(read_sound(path, owner), device, popen)

    def __call__(self):
        return Playback(self.argv, self.data, self.duration_s, self.popen)


def level_of(frame):
    """0..1 input level for the modal's bars: -60 dBFS -> 0, -10 dBFS -> 1."""
    x = np.asarray(frame, dtype=np.float32)
    rms = math.sqrt(float(np.mean(x * x))) if len(x) else 0.0
    db = 20 * math.log10(max(rms, 1e-3) / 32768.0)
    return min(1.0, max(0.0, (db + 60.0) / 50.0))


class VoiceSession:
    """One voice request, shared by the capture thread, the bridge worker and the voice thread."""

    def __init__(self, request_id, recorder=None, ttl_s=30):
        self.request_id = request_id
        self.recorder = recorder
        self.ttl_s = ttl_s                    # wake/listening ttl
        self.decided = threading.Event()      # the wake state got its answer
        self.visible = None                   # True / False once decided
        self.lost = False                     # a later listening update was refused: stop capture
        self.state = None
        self.text = None
        self.sent_at = 0.0
        self.sound_played = False

    def wait_visible(self, timeout):
        self.decided.wait(timeout)
        return self.visible is True

    @property
    def refused(self):
        return self.visible is False or self.lost


class VoiceChannel:
    """Sends voice states for one session at a time. threaded=False sends inline (tests).

    sound: a callable starting the wake sound and returning a Playback-like object (alive(),
    stop(reason)) or None (nothing to supervise)."""

    def __init__(self, client, *, sound=None, sound_guard_ms=700, clock=time.monotonic, threaded=True):
        self.client = client
        self.sound = sound
        self.sound_guard_ms = max(sound_guard_ms, getattr(sound, 'guard_ms', 0))
        self.clock = clock
        self.threaded = threaded
        self.cond = threading.Condition()
        self.queue = collections.deque()
        self.pending_level = None             # (session, level), coalesced
        self.level_sent_at = -1e9
        self.current = None
        self.playing = None                   # (session, Playback) while the wake sound runs
        self.sound_confirmed_at = -1e9
        self.sent = []                        # (state, request_id, level, text, visible) for tests/log
        self.dropped = []                     # (state, request_id) of superseded sessions, never sent
        self.stopping = False
        self.closed = False                   # terminal: set under cond by close(), never cleared
        if threaded:
            self.thread = threading.Thread(target=self._loop, name='voice', daemon=True)
            self.thread.start()

    # -- API (any thread) -----------------------------------------------------------
    def begin(self, request_id, recorder, ttl_s):
        session = VoiceSession(request_id, recorder, max(1, min(90, int(ttl_s))))
        if not self._put((session, 'wake', None)):
            session.visible = False           # closed: the capture thread drops it, no sound
            session.decided.set()
        return session

    def state(self, session, state, text=None):
        self._put((session, state, text))

    def level(self, session, level):
        if session.visible is not True or session.state != 'listening':
            return
        with self.cond:
            self.pending_level = (session, level)
            self.cond.notify()
        if not self.threaded:
            self._maybe_level()

    def close(self):
        """Terminal stop. Queued work is discarded, late RPC results are ignored, and no wake
        sound can start once this returns; one already playing is stopped and reaped first."""
        with self.cond:
            self.closed = True
            self.stopping = True
            self.queue.clear()
            self.pending_level = None
            self.cond.notify()
        self._stop_sound('voice channel closed')

    # -- worker -----------------------------------------------------------------------
    def _put(self, item):
        if not self.threaded:
            if self.closed:
                return False
            self._handle(*item)
            return True
        with self.cond:
            if self.closed:
                return False
            self.queue.append(item)
            self.cond.notify()
        return True

    def _loop(self):
        while True:
            with self.cond:
                if not self.queue and not self.stopping:
                    self.cond.wait(0.05)
                if self.stopping:
                    self.queue.clear()        # close() is terminal: queued work is discarded
                    break
                item = self.queue.popleft() if self.queue else None
            if item is not None:
                self._handle(*item)
                continue
            self._confirm_sound()
            self._maybe_level()
            self._heartbeat()
        self._stop_sound('voice channel closed')

    def _stop_sound(self, reason):
        with self.cond:
            playing, self.playing = self.playing, None
        if playing is not None:
            playing[1].stop(reason)

    def _start_sound(self, session):
        """Start the wake sound and take ownership of it atomically with the closed/current
        check, so close() either sees it in self.playing (and stops it) or it never starts."""
        with self.cond:
            if self.closed or session is not self.current:
                return False
            if session.recorder is not None:
                # Exclude the sound from speech-start detection BEFORE it can reach the mic.
                session.recorder.exclude(self.sound_guard_ms)
            playback = self.sound()
            session.sound_played = True
            if playback is not None:
                self.playing = (session, playback)
        return True

    def _live(self, session):
        """False once closed or superseded: rechecked after every blocking operation."""
        return not self.closed and session is self.current

    def _send(self, session, state, level=None, text=None):
        if self.closed:
            return False
        ttl = session.ttl_s if state in ('wake', 'listening') else TTL[state]
        try:
            self.client.voice(state, session.request_id, ttl_s=ttl, level=level, text=text)
            visible = True
        except IndicatorUnavailable as exc:
            log.warning('voice state %s (request %s) not shown: %s', state, session.request_id, exc)
            visible = False
        except Exception:  # noqa: BLE001 - a broken adapter must not kill the voice thread
            log.exception('voice state %s failed', state)
            visible = False
        session.sent_at = self.clock()
        self.sent.append((state, session.request_id, level, text, visible))
        if state == 'listening' and not visible:
            # The modal is not confirmed on glass: capture and the wake sound stop now.
            session.lost = True
            self._stop_sound('voice modal not confirmed')
        return visible

    def _handle(self, session, state, text):
        if self.closed:
            if state == 'wake':
                session.visible = False
                session.decided.set()
            return
        if state == 'wake':
            # A new request supersedes whatever was current (and its sound).
            self._stop_sound('newer wake')
            self.current = session
            session.state = 'wake'
            visible = self._send(session, 'wake')
            if visible and not self._live(session):
                visible = False             # closed or superseded while the RPC was blocked
            session.visible = visible
            session.decided.set()
            if not visible:
                log.error('voice modal not confirmed visible: request %s dropped, no sound', session.request_id)
                if self.current is session:
                    self.current = None
                return
            if self.sound is not None and not self._start_sound(session):
                session.visible = False
                session.lost = True
                return
            session.state = 'listening'
            self._send(session, 'listening')
            if not self._live(session):
                self._stop_sound('voice channel closed')
                return
            self.sound_confirmed_at = self.clock()
            return
        if self.closed:
            return
        if session is not self.current:
            # A superseded (or never admitted) session: its late states never reach control.
            self.dropped.append((state, session.request_id))
            return
        if session.visible is not True:
            return                      # never confirmed: nothing to update, nothing to close
        if state != 'listening':
            # The sound only ever plays under the confirmed listening modal.
            self._stop_sound('voice state %s' % state)
        session.state, session.text = state, text
        self._send(session, state, text=text)
        if state in FINAL and self.current is session:
            self.current = None

    def _confirm_sound(self):
        """While the wake sound plays, keep proving the listening modal is on glass."""
        playing = self.playing
        if playing is None:
            return
        session, playback = playing
        if not playback.alive():
            self.playing = None
            return
        if session is not self.current or session.lost or session.state != 'listening':
            self._stop_sound('voice session ended')
            return
        if self.clock() - self.sound_confirmed_at >= SOUND_CONFIRM_S:
            self.sound_confirmed_at = self.clock()
            self._send(session, 'listening')

    def _maybe_level(self):
        with self.cond:
            item = self.pending_level
            if item is None or self.clock() - self.level_sent_at < LEVEL_INTERVAL_S:
                return
            self.pending_level = None
        session, level = item
        if session is not self.current or session.state != 'listening' or session.visible is not True:
            return
        self.level_sent_at = self.clock()
        self._send(session, 'listening', level=level)

    def _heartbeat(self):
        session = self.current
        if session is None or session.visible is not True or session.state in FINAL or session.state is None:
            return
        ttl = session.ttl_s if session.state in ('wake', 'listening') else TTL[session.state]
        if self.clock() - session.sent_at >= ttl / 3.0:
            self._send(session, session.state, text=session.text)
