"""openWakeWord-compatible streaming pipeline, CPU only, one thread.

melspectrogram model -> embedding model -> wake-word model ([1,16,96] -> [1,1]).
This reproduces openwakeword 0.6.0 AudioFeatures/Model.predict for fixed 80 ms frames
(1280 samples at 16 kHz) without the openwakeword package and its scipy/sklearn/requests
dependencies. tests/test_wakeword_engine.py checks score parity against openwakeword.

Backends:
  onnx   - onnxruntime 1.23.2, the locked PyPI wheel in vendor/ (Debian's 1.21.0 SIGILLs on the A53)
  tflite - ai_edge_litert.interpreter, or tflite_runtime.interpreter (not in Debian; PyPI)
"""
import hashlib
import json
import os
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
FRAME = 1280                # 80 ms
MEL_CONTEXT = 480           # 3 x 160 samples of history for each melspectrogram call
MEL_WINDOW = 76             # melspectrogram rows per embedding
FEATURES = 16               # embeddings per wake-word inference (~1.3 s)
EXT = {'onnx': '.onnx', 'tflite': '.tflite'}


class ModelError(RuntimeError):
    pass


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b''):
            digest.update(chunk)
    return digest.hexdigest()


def model_files(models_dir, model, runtime, verify=True):
    """Resolve and hash-check the three model files named by models.lock.json."""
    models_dir = Path(models_dir)
    lock = json.loads((models_dir / 'models.lock.json').read_text())
    if lock.get('schema') != 1 or model not in lock['wakeword_models']:
        raise ModelError('model %r is not in models.lock.json' % model)
    entries = {
        'melspectrogram': lock['feature_models']['melspectrogram'][runtime],
        'embedding_model': lock['feature_models']['embedding_model'][runtime],
        model: lock['wakeword_models'][model][runtime],
    }
    out = {}
    for name, entry in entries.items():
        path = models_dir / (name + EXT[runtime])
        if verify:
            if not path.is_file():
                raise ModelError('missing model file %s' % path)
            got = sha256_file(path)
            if got != entry['sha256']:
                raise ModelError('sha256 mismatch for %s: %s' % (path, got))
        out[name] = str(path)
    return out['melspectrogram'], out['embedding_model'], out[model]


class OnnxModel:
    def __init__(self, path):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(path, sess_options=opts, providers=['CPUExecutionProvider'])
        self.input = self.session.get_inputs()[0].name

    def __call__(self, x):
        return self.session.run(None, {self.input: x})[0]


def _tflite_interpreter():
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        try:
            from tflite_runtime.interpreter import Interpreter
        except ImportError:
            raise ModelError('tflite runtime missing: install ai-edge-litert or tflite-runtime, '
                             'or set "runtime": "onnx"') from None
    return Interpreter


class TfliteModel:
    def __init__(self, path, input_shape=None):
        self.interpreter = _tflite_interpreter()(model_path=path, num_threads=1)
        if input_shape is not None:
            self.interpreter.resize_tensor_input(0, list(input_shape), strict=True)
        self.interpreter.allocate_tensors()
        self.shape = tuple(self.interpreter.get_input_details()[0]['shape'])
        self.input = self.interpreter.get_input_details()[0]['index']
        self.output = self.interpreter.get_output_details()[0]['index']

    def resize(self, shape):
        if tuple(shape) != self.shape:
            self.interpreter.resize_tensor_input(0, list(shape), strict=True)
            self.interpreter.allocate_tensors()
            self.shape = tuple(shape)

    def __call__(self, x):
        self.resize(x.shape)
        self.interpreter.set_tensor(self.input, x)
        self.interpreter.invoke()
        return self.interpreter.get_tensor(self.output)


def load_models(runtime, mel_path, emb_path, ww_path):
    if runtime == 'onnx':
        return OnnxModel(mel_path), OnnxModel(emb_path), OnnxModel(ww_path)
    if runtime == 'tflite':
        # Steady state is always 1760 samples; resizing per call would reallocate.
        return (TfliteModel(mel_path, (1, FRAME + MEL_CONTEXT)), TfliteModel(emb_path),
                TfliteModel(ww_path))
    raise ModelError('unknown runtime %r' % runtime)


class WakeWordEngine:
    """Feed exactly FRAME int16 samples per call; returns the wake-word score (0..1)."""

    def __init__(self, mel, emb, ww, warmup_frames=FEATURES):
        self.mel_model, self.emb_model, self.ww_model = mel, emb, ww
        self.warmup_frames = warmup_frames
        self.reset()

    @classmethod
    def from_config(cls, cfg, verify=True):
        paths = model_files(cfg['models_dir'], cfg['model'], cfg['runtime'], verify=verify)
        return cls(*load_models(cfg['runtime'], *paths))

    def reset(self):
        self.tail = np.zeros(0, dtype=np.int16)
        self.mel = np.ones((MEL_WINDOW, 32), dtype=np.float32)
        # openwakeword seeds this with embeddings of random noise; the first `warmup_frames`
        # scores are forced to 0 below, which flushes the seed out of the 16-frame window.
        self.features = np.zeros((FEATURES, 96), dtype=np.float32)
        self.frames = 0

    def _melspectrogram(self, samples):
        out = self.mel_model(samples.astype(np.float32)[None, :])
        return np.squeeze(out) / 10.0 + 2.0

    def process(self, frame):
        frame = np.asarray(frame)
        if frame.dtype != np.int16 or frame.shape != (FRAME,):
            raise ValueError('frame must be %d int16 samples' % FRAME)
        raw = np.concatenate((self.tail, frame))
        self.tail = raw[-MEL_CONTEXT:].copy()
        spec = self._melspectrogram(raw).astype(np.float32)
        self.mel = np.vstack((self.mel, spec))[-MEL_WINDOW:]
        window = self.mel[None, :, :, None]
        embedding = np.asarray(self.emb_model(window), dtype=np.float32).reshape(1, 96)
        self.features = np.vstack((self.features, embedding))[-FEATURES:]
        self.frames += 1
        score = float(np.asarray(self.ww_model(self.features[None, :, :])).reshape(-1)[0])
        if self.frames <= self.warmup_frames:
            return 0.0
        return score


class Detector:
    """Threshold + refractory on the audio clock (frame counts), not wall time."""

    def __init__(self, threshold, refractory_s):
        self.threshold = float(threshold)
        self.refractory = max(1, int(round(refractory_s * SAMPLE_RATE / FRAME)))
        self.frame = 0
        self.last = None

    def update(self, score):
        self.frame += 1
        if score < self.threshold:
            return False
        if self.last is not None and self.frame - self.last < self.refractory:
            return False
        self.last = self.frame
        return True

    def hold(self):
        """Restart the refractory window now (used after a request recording ends)."""
        self.last = self.frame


def frames_of(samples):
    """Split int16 audio into whole 80 ms frames (the tail is dropped)."""
    samples = np.asarray(samples, dtype=np.int16)
    for start in range(0, len(samples) - FRAME + 1, FRAME):
        yield samples[start:start + FRAME]


def score_clip(engine, samples, pad_s=1.0):
    """Max score over a clip padded with silence, like openwakeword's predict_clip."""
    pad = np.zeros(int(SAMPLE_RATE * pad_s), dtype=np.int16)
    engine.reset()
    scores = [engine.process(f) for f in frames_of(np.concatenate((pad, samples, pad)))]
    return max(scores) if scores else 0.0, scores


def available_runtimes():
    found = []
    try:
        import onnxruntime  # noqa: F401
        found.append('onnx')
    except ImportError:
        pass
    try:
        _tflite_interpreter()
        found.append('tflite')
    except ModelError:
        pass
    return found


if __name__ == '__main__':  # pragma: no cover - manual check
    print(json.dumps({'runtimes': available_runtimes(), 'pid': os.getpid()}))
