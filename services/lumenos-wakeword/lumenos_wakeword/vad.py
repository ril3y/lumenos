"""Request recording after the wake word: speech start, end of speech, hard limits.

VAD frames are 20 ms (320 samples), so one 80 ms frame is four VAD decisions.
webrtcvad is used when importable (it is not packaged in Debian trixie); otherwise an
energy VAD with a noise floor learned from the audio just before the trigger.
"""
import math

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
    'speech' (audio() holds the request), 'no_speech' or 'max_length' (also has audio)."""

    def __init__(self, vad, req, preroll=None, noise=None):
        self.vad = vad
        self.max_samples = int(req['max_s'] * SAMPLE_RATE)
        self.silence_frames = max(1, req['silence_ms'] // VAD_MS)
        self.start_frames = max(1, int(req['start_timeout_s'] * 1000) // VAD_MS)
        preroll = np.zeros(0, dtype=np.int16) if preroll is None else np.asarray(preroll, dtype=np.int16)
        # The noise floor comes from the longer pre-trigger ring when given: the preroll
        # itself mostly holds the wake word.
        vad.calibrate(preroll if noise is None else np.asarray(noise, dtype=np.int16))
        self.chunks = [preroll.copy()] if len(preroll) else []
        self.samples = len(preroll)
        self.seen = 0
        self.speech_frames = 0
        self.quiet = 0
        self.started = False
        self.result = None

    def push(self, frame):
        if self.result is not None:
            return self.result
        frame = np.asarray(frame, dtype=np.int16)
        room = self.max_samples - self.samples
        frame = frame[:room]
        self.chunks.append(frame.copy())
        self.samples += len(frame)
        for i in range(0, len(frame) - VAD_FRAME + 1, VAD_FRAME):
            self.seen += 1
            if self.vad.is_speech(frame[i:i + VAD_FRAME]):
                self.speech_frames += 1
                self.quiet = 0
                # Two speech frames in a row (40 ms) start the request; one click does not.
                if self.speech_frames >= 2:
                    self.started = True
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
