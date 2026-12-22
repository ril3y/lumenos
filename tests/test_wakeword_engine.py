"""Real-model tests for the wake-word pipeline (zeus x86). They need numpy, onnxruntime
and/or ai-edge-litert, and the training tree with the locked models + validation clips:

  /fast-pool/projects/lumenos-wakeword/venv/bin/python -I -m unittest discover -s tests -p test_wakeword_engine.py

Anything missing -> the test is skipped with the reason.
"""
import tempfile
import unittest
import wave
from pathlib import Path

from wakeword_support import HAVE_NUMPY, WAKEWORD_ROOT, stage_models

if HAVE_NUMPY:
    import numpy as np
    from lumenos_wakeword import config as C
    from lumenos_wakeword import net as N
    from lumenos_wakeword.audio import ArrayCapture, read_wav
    from lumenos_wakeword.daemon import WakeWordService
    from lumenos_wakeword.engine import FRAME, SAMPLE_RATE, ModelError, WakeWordEngine, available_runtimes, score_clip

POSITIVES = WAKEWORD_ROOT / 'work/hey_lumen/positive_test'
NEGATIVES = WAKEWORD_ROOT / 'work/hey_lumen/negative_test'
N_CLIPS = 40


def runtimes():
    return available_runtimes() if HAVE_NUMPY else []


@unittest.skipUnless(HAVE_NUMPY and runtimes(), 'numpy and onnxruntime/ai-edge-litert required')
class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.models = stage_models(Path(cls.tmp.name) / 'models')
        if cls.models is None or not POSITIVES.is_dir():
            raise unittest.SkipTest('models or validation clips not found under %s' % WAKEWORD_ROOT)
        cls.engines = {rt: WakeWordEngine.from_config(cls.cfg(rt)) for rt in runtimes()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def cfg(cls, runtime, **extra):
        return C.validate(dict({'models_dir': str(cls.models), 'runtime': runtime}, **extra))

    def clips(self, folder, count):
        names = sorted(folder.glob('*.wav'), key=lambda p: int(p.stem))[:count]
        return [read_wav(p) for p in names]

    def test_positive_validation_clips_trigger(self):
        for rt, engine in self.engines.items():
            hits = sum(score_clip(engine, clip)[0] >= 0.5 for clip in self.clips(POSITIVES, N_CLIPS))
            with self.subTest(runtime=rt):
                # openWakeWord reports 23.7% on its own metric; clip-max scoring is higher.
                self.assertGreaterEqual(hits, N_CLIPS // 4, '%s: %d/%d positives' % (rt, hits, N_CLIPS))

    def test_silence_and_noise_never_trigger(self):
        rng = np.random.default_rng(7)
        sources = {'silence': np.zeros(SAMPLE_RATE * 10, dtype=np.int16),
                   'white': (rng.standard_normal(SAMPLE_RATE * 30) * 1500).astype(np.int16),
                   'hum': (2000 * np.sin(2 * np.pi * 60 * np.arange(SAMPLE_RATE * 10) / SAMPLE_RATE)).astype(np.int16)}
        for rt, engine in self.engines.items():
            for name, audio in sources.items():
                with self.subTest(runtime=rt, source=name):
                    self.assertLess(score_clip(engine, audio)[0], 0.5)

    def test_negative_validation_clips_rarely_trigger(self):
        engine = next(iter(self.engines.values()))
        hits = sum(score_clip(engine, clip)[0] >= 0.5 for clip in self.clips(NEGATIVES, N_CLIPS))
        self.assertLessEqual(hits, 2)

    def test_runtimes_agree(self):
        if len(self.engines) < 2:
            self.skipTest('only one runtime installed')
        clip = self.clips(POSITIVES, 2)[1]
        a, b = (score_clip(e, clip)[1] for e in self.engines.values())
        self.assertLess(max(abs(x - y) for x, y in zip(a, b)), 0.02)

    def test_parity_with_openwakeword(self):
        try:
            from openwakeword.model import Model
        except ImportError:
            self.skipTest('openwakeword not installed')
        rt = 'onnx' if 'onnx' in self.engines else 'tflite'
        ext = '.' + rt
        model = Model(wakeword_models=[str(self.models / ('hey_lumen' + ext))], inference_framework=rt,
                      melspec_model_path=str(self.models / ('melspectrogram' + ext)),
                      embedding_model_path=str(self.models / ('embedding_model' + ext)))
        for clip in self.clips(POSITIVES, 5):
            mine = score_clip(self.engines[rt], clip)[1]
            model.reset()
            ref = [p['hey_lumen'] for p in model.predict_clip(clip, padding=1)]
            n = min(len(mine), len(ref))
            # The first 20 frames hold each implementation's own warm-up seed.
            self.assertLess(max(abs(x - y) for x, y in zip(mine[20:n], ref[20:n])), 1e-4)

    def test_hash_mismatch_refused(self):
        rt = next(iter(self.engines))
        with tempfile.TemporaryDirectory() as d:
            bad = stage_models(Path(d) / 'm')
            path = bad / ('hey_lumen.' + rt)
            data = bytearray(path.read_bytes())
            data[-1] ^= 1
            path.write_bytes(bytes(data))
            with self.assertRaises(ModelError):
                WakeWordEngine.from_config(self.cfg(rt, models_dir=str(bad)))

    def test_bench_runs(self):
        import contextlib
        import io
        import json
        from wakeword_support import SERVICE, load_tool
        bench = load_tool('wakeword_bench', SERVICE / 'lumenos-wakeword-bench')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            bench.main(['--config', '/nonexistent', '--models-dir', str(self.models), '--runtime', next(iter(self.engines)),
                        '--seconds', '1', '--unpaced'])
        result = json.loads(out.getvalue())
        self.assertEqual(result['frames'], 12)
        self.assertEqual(set(result['inference_ms']), {'p50', 'p95', 'p99', 'max'})

    def test_full_service_on_a_real_positive(self):
        """Real model -> trigger -> VAD -> bridge POST, on a validation positive + a request."""
        rt = next(iter(self.engines))
        cfg = self.cfg(rt, bridge={'url': 'https://192.168.1.10/u'})
        clip = self.clips(POSITIVES, 2)[1]                     # scores 0.77 on hey_lumen
        t = np.arange(int(1.5 * SAMPLE_RATE)) / SAMPLE_RATE
        request = (6000 * np.sin(2 * np.pi * 250 * t) * (1 + np.sin(2 * np.pi * 3 * t)) / 2).astype(np.int16)
        room = (np.random.default_rng(3).standard_normal(SAMPLE_RATE * 2) * 40).astype(np.int16)
        audio = np.concatenate((room, clip, request, room, room))
        posted = []
        bridge = N.BridgeClient(cfg['bridge'], poster=lambda url, body, headers, **k: posted.append(bytes(body[:4])) or (202, b''))
        service = WakeWordService(cfg, WakeWordEngine.from_config(cfg), N.LogNotifier(), bridge, threaded=False)
        service.run(ArrayCapture(audio))
        kinds = [e[0] for e in service.events]
        self.assertEqual(kinds[:3], ['trigger', 'request', 'bridge'], service.events)
        self.assertEqual(service.events[2], ('bridge', 'sent'))
        self.assertEqual(posted, [b'RIFF'])


if __name__ == '__main__':
    unittest.main()
