"""Microphone capture -> 16 kHz mono int16 frames of 80 ms.

The Mirror's mics are SAI5 I2S at 48 kHz S32 2ch (docs/drivers/D5-mic.md). The default
capture reads the ALSA "mic" PCM from /etc/asound.conf (softvol gain -> dsnoop -> hw:0,1)
with arecord at its native rate/format, picks one channel and decimates 48k -> 16k here with
a windowed-sinc low-pass, so we never depend on ALSA plug's linear resampler (it aliases).
No audio is written anywhere by this module.
"""
import io
import subprocess
import wave

import numpy as np

from .engine import FRAME, SAMPLE_RATE

FORMAT_BYTES = {'S16_LE': 2, 'S32_LE': 4}


def capture_argv(cap):
    """Fixed argv (no shell) for the configured capture backend."""
    rate, channels, fmt = cap['rate'], cap['channels'], cap['format']
    if cap['backend'] == 'alsa':
        return ['/usr/bin/arecord', '-q', '-D', cap['device'], '-t', 'raw', '-f', fmt,
                '-r', str(rate), '-c', str(channels)]
    if cap['backend'] == 'pipewire':
        argv = ['/usr/bin/pw-record', '--rate', str(rate), '--channels', str(channels),
                '--format', {'S16_LE': 's16', 'S32_LE': 's32'}[fmt]]
        if cap['device']:
            argv += ['--target', cap['device']]
        return argv + ['-']
    raise ValueError('unknown capture backend')


def lowpass_taps(factor, taps=63):
    """Hamming-windowed sinc, cutoff 0.45 of the output Nyquist band."""
    cutoff = 0.9 / (2.0 * factor)
    n = np.arange(taps) - (taps - 1) / 2.0
    h = 2 * cutoff * np.sinc(2 * cutoff * n) * np.hamming(taps)
    return (h / h.sum()).astype(np.float32)


class Converter:
    """Raw interleaved PCM bytes -> int16 mono 16 kHz, stateful across chunks."""

    def __init__(self, rate, channels, fmt, channel=0):
        if rate % SAMPLE_RATE:
            raise ValueError('capture rate must be a multiple of 16000')
        self.factor = rate // SAMPLE_RATE
        self.channels, self.channel = channels, channel
        self.width = FORMAT_BYTES[fmt]
        self.dtype = np.dtype('<i2' if self.width == 2 else '<i4')
        self.scale = 1.0 if self.width == 2 else 1.0 / 65536.0
        self.taps = lowpass_taps(self.factor) if self.factor > 1 else None
        self.history = np.zeros(0 if self.taps is None else len(self.taps) - 1, dtype=np.float32)
        self.phase = 0
        self.pending = b''

    @property
    def input_frame_bytes(self):
        """Bytes of raw input that make one 80 ms output frame."""
        return FRAME * self.factor * self.channels * self.width

    def push(self, raw):
        data = self.pending + bytes(raw)
        whole = len(data) - len(data) % (self.width * self.channels)
        self.pending = data[whole:]
        samples = np.frombuffer(data[:whole], dtype=self.dtype).reshape(-1, self.channels)[:, self.channel]
        mono = samples.astype(np.float32) * self.scale
        if self.taps is not None:
            padded = np.concatenate((self.history, mono))
            filtered = np.convolve(padded, self.taps, mode='valid')
            self.history = padded[len(padded) - (len(self.taps) - 1):]
            out = filtered[self.phase::self.factor]
            self.phase = (self.phase - len(filtered)) % self.factor
        else:
            out = mono
        return np.clip(np.rint(out), -32768, 32767).astype(np.int16)


class Framer:
    """Accumulate int16 samples and yield whole 80 ms frames."""

    def __init__(self):
        self.buffer = np.zeros(0, dtype=np.int16)

    def push(self, samples):
        self.buffer = np.concatenate((self.buffer, samples))
        while len(self.buffer) >= FRAME:
            frame, self.buffer = self.buffer[:FRAME].copy(), self.buffer[FRAME:]
            yield frame


class ProcessCapture:
    """Runs arecord/pw-record and yields 80 ms frames. Raises EOFError when it exits."""

    def __init__(self, cap, popen=subprocess.Popen):
        self.converter = Converter(cap['rate'], cap['channels'], cap['format'], cap['channel'])
        self.framer = Framer()
        self.proc = popen(capture_argv(cap), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=None, close_fds=True, env={'PATH': '/usr/bin:/bin', 'LANG': 'C'})

    def frames(self):
        size = self.converter.input_frame_bytes
        while True:
            raw = self.proc.stdout.read(size)
            if not raw:
                raise EOFError('capture process ended (exit %s)' % self.proc.poll())
            yield from self.framer.push(self.converter.push(raw))

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


class ArrayCapture:
    """Test/bench source: frames from an int16 array, optionally looped."""

    def __init__(self, samples, loop=False):
        self.samples, self.loop = np.asarray(samples, dtype=np.int16), loop

    def frames(self):
        while True:
            framer = Framer()
            yield from framer.push(self.samples)
            if not self.loop:
                return

    def close(self):
        pass


def wav_bytes(samples, rate=SAMPLE_RATE):
    """16-bit mono WAV in memory (a bytearray, so callers can zero it afterwards)."""
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.asarray(samples, dtype='<i2').tobytes())
    return bytearray(out.getbuffer())


def read_wav(path):
    """16 kHz mono 16-bit WAV -> int16 array (tests, bench, sample tools)."""
    with wave.open(str(path), 'rb') as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, SAMPLE_RATE):
            raise ValueError('%s: need 16 kHz mono 16-bit WAV' % path)
        return np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').astype(np.int16)


def scrub(*buffers):
    """Zero audio buffers we own before dropping them (best effort; Python may hold copies)."""
    for buf in buffers:
        if isinstance(buf, np.ndarray) and buf.flags.writeable:
            buf.fill(0)
        elif isinstance(buf, bytearray):
            buf[:] = bytes(len(buf))
