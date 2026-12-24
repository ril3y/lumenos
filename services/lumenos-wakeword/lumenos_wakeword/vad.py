"""Request recording after the wake word: speech start, end of speech, hard limits.

VAD frames are 20 ms (320 samples), so one 80 ms frame is four VAD decisions.
webrtcvad is used when importable (it is not packaged in Debian trixie); otherwise an
energy VAD with a noise floor learned from the audio just before the trigger.
"""
import math
import threading

import numpy as np

from .engine import SAMPLE_RATE

VAD_FRAME = 320            # 20 ms
VAD_MS = 20
ABS_FLOOR_DBFS = -60.0     # nothing quieter than this is ever speech


def dbfs(samples):
    x = samples.astype(np.float32)
    rms = math.sqrt(float(np.mean(x * x))) if len(x) else 0.0
    return 20 * math.log10(max(rms, 1e-3) / 32768.0)


class EnergyVad:
    name = 'energy'

    def __init__(self, margin_db=9.0, noise_floor_dbfs=-50.0):
        self.margin = margin_db
        self.floor = noise_floor_dbfs

    def calibrate(self, samples):
        """Noise floor = 20th percentile of 20 ms energies in the pre-trigger audio."""
        levels = [dbfs(samples[i:i + VAD_FRAME]) for i in range(0, len(samples) - VAD_FRAME + 1, VAD_FRAME)]
        if levels:
            self.floor = float(np.percentile(levels, 20))

    def is_speech(self, chunk):
        level = dbfs(chunk)
        return level > ABS_FLOOR_DBFS and level >= self.floor + self.margin


class WebrtcVad:
    name = 'webrtc'

    def __init__(self, aggressiveness=2):
        import webrtcvad
        self.vad = webrtcvad.Vad(int(aggressiveness))

    def calibrate(self, samples):
        pass

    def is_speech(self, chunk):
        return self.vad.is_speech(chunk.astype('<i2').tobytes(), SAMPLE_RATE)


def make_vad(req):
    if req['vad'] in ('auto', 'webrtc'):
        try:
            return WebrtcVad(req['aggressiveness'])
        except ImportError:
            if req['vad'] == 'webrtc':
                raise
    return EnergyVad(req['energy_margin_db'])


class Recorder:
    """Collects one request. push(frame) -> None while recording, else a result string:
    'speech' (audio() holds the request), 'no_speech' or 'max_length' (also has audio).

    Timing (all on the audio clock, counted from detection):
    - the pre-roll is kept at the front and counts toward max_s (the WAV is never longer);
    - speech can START only after the start guard (the wake-word tail right after detection)
      and outside any exclude() window (the wake sound played through the speakers). Those
      frames are still recorded: only the decision "the request has begun" ignores them, so a
      beep or the end of "lumen" followed by a pause can never end the request early;
    - before speech starts nothing ends the request except start_timeout_s (no_speech);
    - after it starts, silence_ms of non-speech ends it ('speech'), max_s caps it.
    """

    START_RUN = 2          # consecutive 20 ms speech decisions (40 ms) that start the request

    def __init__(self, vad, req, preroll=None, noise=None):
        self.vad = vad
        self.max_samples = int(req['max_s'] * SAMPLE_RATE)
        self.silence_frames = max(1, req['silence_ms'] // VAD_MS)
        self.start_frames = max(1, int(req['start_timeout_s'] * 1000) // VAD_MS)
        self.guard_until = req.get('start_guard_ms', 0) // VAD_MS
        preroll = np.zeros(0, dtype=np.int16) if preroll is None else np.asarray(preroll, dtype=np.int16)
        # The noise floor comes from the longer pre-trigger ring when given: the preroll
        # itself mostly holds the wake word.
        vad.calibrate(preroll if noise is None else np.asarray(noise, dtype=np.int16))
        self.chunks = [preroll.copy()] if len(preroll) else []
        self.samples = len(preroll)
        self.seen = 0              # 20 ms decisions since detection
        self.speech_frames = 0
        self.quiet = 0
        self.started = False
        self.started_at = None     # decision index where the request began
        self.last_speech = None    # decision index of the last speech decision
        self.result = None
        self._exclude_ms = 0       # set from another thread (the voice thread), applied here
        self._lock = threading.Lock()

    def exclude(self, ms):
        """No speech may START during the next `ms` of audio (the wake sound). Safe to call from
        another thread; it takes effect at the next push()."""
        with self._lock:
            self._exclude_ms = max(self._exclude_ms, int(ms))

    def push(self, frame):
        if self.result is not None:
            return self.result
        with self._lock:
            ms, self._exclude_ms = self._exclude_ms, 0
        if ms:
            self.guard_until = max(self.guard_until, self.seen + ms // VAD_MS)
            if not self.started:
                self.speech_frames = 0
        frame = np.asarray(frame, dtype=np.int16)
        room = self.max_samples - self.samples
        frame = frame[:room]
        self.chunks.append(frame.copy())
        self.samples += len(frame)
        for i in range(0, len(frame) - VAD_FRAME + 1, VAD_FRAME):
            self.seen += 1
            guarded = not self.started and self.seen <= self.guard_until
            if not guarded and self.vad.is_speech(frame[i:i + VAD_FRAME]):
                self.speech_frames += 1
                self.quiet = 0
                self.last_speech = self.seen
                if not self.started and self.speech_frames >= self.START_RUN:
                    self.started = True
                    self.started_at = self.seen
            else:
                self.speech_frames = 0
                if self.started:
                    self.quiet += 1
                    if self.quiet >= self.silence_frames:
                        self.result = 'speech'
                        return self.result
            if not self.started and self.seen >= self.start_frames:
                self.result = 'no_speech'
                return self.result
        if self.samples >= self.max_samples:
            self.result = 'max_length' if self.started else 'no_speech'
        return self.result

    def audio(self):
        return np.concatenate(self.chunks) if self.chunks else np.zeros(0, dtype=np.int16)

    def scrub(self):
        for chunk in self.chunks:
            chunk.fill(0)
        self.chunks = []
