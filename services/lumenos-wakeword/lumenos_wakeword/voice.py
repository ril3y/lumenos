"""Voice modal states for the Mirror (voice-first-class contract, section 2) and the wake sound.

The daemon tells control what the voice request is doing over the indicator socket (op
"voice"): wake -> listening (with input level, <= 10 updates/s) -> thinking -> answered |
error | idle. Control shows the voice modal and answers visible:true only after the renderer
ACKed that exact state and request id.

Riley's rule: no sound without a visible message. The wake sound plays only after the wake
state came back visible:true. A wake that is not confirmed visible (refused, not visible,
adapter missing or slow) drops the request: no sound, and the audio buffered since detection
is zeroed and never sent.

All socket traffic runs on this module's own thread, never on the capture thread (a blocked
capture thread overflows the arecord pipe and loses audio). Every non-final state is re-sent
before a third of its ttl_s has passed, so control's dead-man timer clears the modal only if
this process stops talking.
"""
import collections
import io
import logging
import math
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


def chime_wav(rate=48000):
    """The wake sound: two short rising notes (~0.23 s), built in memory (no sound file)."""
    parts = []
    for freq, dur in ((660.0, 0.09), (990.0, 0.14)):
        n = int(rate * dur)
        i = np.arange(n)
        env = np.minimum(1.0, np.minimum(i / (rate * 0.008), (n - i) / (rate * 0.008)))
        parts.append((32767 * 0.3 * env * np.sin(2 * math.pi * freq * i / rate)).astype('<i2'))
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.concatenate(parts).tobytes())
    return out.getvalue()


def make_player(device, popen=subprocess.Popen):
    """A callable that plays the wake sound on an ALSA PCM without blocking the caller."""
    data = chime_wav()
    argv = [APLAY, '-q', '-D', device, '-t', 'wav', '-']

    def play():
        def run():
            try:
                proc = popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True, env={'PATH': '/usr/bin:/bin', 'LANG': 'C'})
                try:
                    proc.communicate(data, timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
            except OSError as exc:
                log.warning('wake sound not played: %s', exc)
        threading.Thread(target=run, name='wake-sound', daemon=True).start()
    return play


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
    """Sends voice states for one session at a time. threaded=False sends inline (tests)."""

    def __init__(self, client, *, sound=None, sound_guard_ms=700, clock=time.monotonic, threaded=True):
        self.client = client
        self.sound = sound
        self.sound_guard_ms = sound_guard_ms
        self.clock = clock
        self.threaded = threaded
        self.cond = threading.Condition()
        self.queue = collections.deque()
        self.pending_level = None             # (session, level), coalesced
        self.level_sent_at = -1e9
        self.current = None
        self.sent = []                        # (state, request_id, level, text, visible) for tests/log
        self.stopping = False
        if threaded:
            self.thread = threading.Thread(target=self._loop, name='voice', daemon=True)
            self.thread.start()

    # -- API (any thread) -----------------------------------------------------------
    def begin(self, request_id, recorder, ttl_s):
        session = VoiceSession(request_id, recorder, max(1, min(90, int(ttl_s))))
        self._put((session, 'wake', None))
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
        with self.cond:
            self.stopping = True
            self.cond.notify()

    # -- worker -----------------------------------------------------------------------
    def _put(self, item):
        if not self.threaded:
            self._handle(*item)
            return
        with self.cond:
            self.queue.append(item)
            self.cond.notify()

    def _loop(self):
        while True:
            with self.cond:
                if not self.queue and not self.stopping:
                    self.cond.wait(0.05)
                if self.stopping and not self.queue:
                    return
                item = self.queue.popleft() if self.queue else None
            if item is not None:
                self._handle(*item)
                continue
            self._maybe_level()
            self._heartbeat()

    def _send(self, session, state, level=None, text=None):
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
        return visible

    def _handle(self, session, state, text):
        if state == 'wake':
            self.current = session
            session.state = 'wake'
            visible = self._send(session, 'wake')
            session.visible = visible
            session.decided.set()
            if not visible:
                log.error('voice modal not confirmed visible: request %s dropped, no sound', session.request_id)
                if self.current is session:
                    self.current = None
                return
            if self.sound is not None:
                # Exclude the sound from speech-start detection BEFORE it can reach the mic.
                if session.recorder is not None:
                    session.recorder.exclude(self.sound_guard_ms)
                self.sound()
                session.sound_played = True
            session.state = 'listening'
            if not self._send(session, 'listening'):
                session.lost = True
            return
        if session.visible is not True:
            return                      # never confirmed: nothing to update, nothing to close
        session.state, session.text = state, text
        visible = self._send(session, state, text=text)
        if state == 'listening' and not visible:
            session.lost = True
        if state in FINAL and self.current is session:
            self.current = None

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
        if not self._send(session, 'listening', level=level):
            session.lost = True

    def _heartbeat(self):
        session = self.current
        if session is None or session.visible is not True or session.state in FINAL or session.state is None:
            return
        ttl = session.ttl_s if session.state in ('wake', 'listening') else TTL[session.state]
        if self.clock() - session.sent_at >= ttl / 3.0:
            ok = self._send(session, session.state, text=session.text)
            if not ok and session.state == 'listening':
                session.lost = True
