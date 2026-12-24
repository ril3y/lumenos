"""lumenos-wakeword service logic: config, refractory, VAD, resampling, bridge client,
toasts, collect mode and the no-disk-write guarantee. Needs numpy only (fake engine)."""
import builtins
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from wakeword_support import HAVE_NUMPY, REPO, load_tool

if HAVE_NUMPY:
    import numpy as np
    from lumenos_wakeword import config as C
    from lumenos_wakeword import net as N
    from lumenos_wakeword.audio import ArrayCapture, Converter, Framer, capture_argv, read_wav, wav_bytes
    from lumenos_wakeword.daemon import TEXT, WakeWordService, network_dropin
    from lumenos_wakeword.engine import FRAME, SAMPLE_RATE, Detector
    from lumenos_wakeword.spool import Spool, SpoolFull
    from lumenos_wakeword.vad import EnergyVad, Recorder

stub = load_tool('voice_bridge_stub', REPO / 'tools/voice-bridge-stub.py')


def tone(seconds, freq=440.0, amp=8000, rate=SAMPLE_RATE if HAVE_NUMPY else 16000):
    t = np.arange(int(seconds * rate)) / rate
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def quiet(seconds, amp=30, seed=0):
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(int(seconds * SAMPLE_RATE)) * amp).astype(np.int16)


class StubBridge:
    def __init__(self, delay_s=0.0, token=None):
        self.entries = []
        self.server = stub.serve('127.0.0.1', 0, token=token, delay_s=delay_s, log=self.entries.append)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = 'http://127.0.0.1:%d/utterance' % self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def bridge_cfg(url=None, **extra):
    cfg = C.validate({'bridge': dict({'url': url, 'allow_plaintext': True}, **extra)})
    return cfg['bridge']


class FakeEngine:
    """Scores from a script: trigger on chosen frame numbers."""

    def __init__(self, hot_frames, score=0.9):
        self.hot, self.score, self.n, self.resets = set(hot_frames), score, 0, 0

    def process(self, frame):
        self.n += 1
        return self.score if self.n in self.hot else 0.01

    def reset(self):
        self.resets += 1


def utterance():
    """Room tone, the wake word stand-in, a request, then silence."""
    return np.concatenate((quiet(2.0), tone(0.6), quiet(0.3), tone(1.5, 300), quiet(4.0, seed=1)))


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class ConfigTests(unittest.TestCase):
    def test_defaults_are_off_and_safe(self):
        cfg = C.validate({})
        self.assertFalse(cfg['collect']['enabled'])
        self.assertIsNone(cfg['bridge']['url'])
        self.assertEqual(cfg['notify']['backend'], 'log')
        self.assertEqual((cfg['threshold'], cfg['runtime']), (0.3, 'onnx'))

    def test_example_config_validates(self):
        C.loads((REPO / 'services/lumenos-wakeword/wakeword.example.json').read_bytes())

    def test_refusals(self):
        bad = [
            {'threshold': 1.5}, {'threshold': True}, {'model': '../x'}, {'runtime': 'cuda'},
            {'unknown': 1}, {'capture': {'device': '-Dhw'}}, {'capture': {'rate': 44100}},
            {'capture': {'channels': 2, 'channel': 2}}, {'request': {'max_s': 30}},
            {'bridge': {'url': 'http://192.168.1.10/u'}},                       # plaintext not allowed
            {'bridge': {'url': 'http://8.8.8.8/u', 'allow_plaintext': True}},  # public plaintext
            {'bridge': {'url': 'ftp://x/u'}}, {'bridge': {'url': 'https://u:p@x/u'}},
            {'notify': {'backend': 'https-transitional'}},                      # needs url
            {'notify': {'backend': 'https-transitional', 'url': 'http://192.168.1.5:8443'}},
            {'notify': {'backend': 'control'}},                                 # renamed: transitional is explicit
            {'indicator': {'peer_user': 'Bad User'}}, {'indicator': {'required_for_listening': 1}},
            {'collect': {'enabled': 'yes'}}, {'collect': {'spool': 'relative'}},
        ]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(C.ConfigError):
                C.validate(value)

    def test_json_strictness(self):
        for raw in (b'{"threshold":0.5,"threshold":0.6}', b'{"threshold":NaN}', b'[]', b'', b'{'):
            with self.subTest(raw=raw), self.assertRaises(C.ConfigError):
                C.loads(raw)

    def test_capture_argv_is_fixed(self):
        cfg = C.validate({})
        self.assertEqual(capture_argv(cfg['capture']),
                         ['/usr/bin/arecord', '-q', '-D', 'mic', '-t', 'raw', '-f', 'S32_LE', '-r', '48000', '-c', '2'])
        pw = C.validate({'capture': {'backend': 'pipewire', 'device': 'alsa_input.platform-sound-tas5806.capture.1.0',
                                     'rate': 16000, 'channels': 1, 'format': 'S16_LE'}})
        self.assertEqual(capture_argv(pw['capture'])[-3:], ['--target', 'alsa_input.platform-sound-tas5806.capture.1.0', '-'])

    def test_network_dropin_lists_only_configured_hosts(self):
        cfg = C.validate({'bridge': {'url': 'http://192.168.1.10:8790/utterance', 'allow_plaintext': True},
                          'notify': {'backend': 'https-transitional', 'url': 'https://192.168.1.196:8443'}})
        self.assertIn('IPAddressAllow=192.168.1.10 192.168.1.196\n', network_dropin(cfg))
        self.assertIn('# no bridge/notify host', network_dropin(C.validate({})))


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class DetectorTests(unittest.TestCase):
    def test_threshold_and_refractory(self):
        d = Detector(0.5, 1.5)                    # 1.5 s = 19 frames
        fired = [i for i in range(1, 60) if d.update(0.9 if i in (5, 6, 10, 23, 24, 50) else 0.1)]
        self.assertEqual(fired, [5, 24, 50])
        self.assertFalse(Detector(0.5, 1).update(0.4999))
        self.assertTrue(Detector(0.5, 1).update(0.5))

    def test_hold_restarts_window(self):
        d = Detector(0.5, 1.0)                    # 12.5 -> 12 frames... rounded to 12
        for _ in range(30):
            d.update(0.0)
        d.hold()
        self.assertFalse(any(d.update(0.9) for _ in range(d.refractory - 1)))
        self.assertTrue(d.update(0.9))


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class VadTests(unittest.TestCase):
    req = None

    def setUp(self):
        self.req = C.validate({})['request']

    def run_recorder(self, audio, noise=None, req=None):
        rec = Recorder(EnergyVad(self.req['energy_margin_db']), req or self.req, noise=noise if noise is not None else quiet(1.5))
        n = 0
        for start in range(0, len(audio) - FRAME + 1, FRAME):
            n += 1
            result = rec.push(audio[start:start + FRAME])
            if result:
                return result, n, rec
        return None, n, rec

    def test_end_of_speech(self):
        audio = np.concatenate((quiet(0.2), tone(1.2), quiet(3)))
        result, frames, rec = self.run_recorder(audio)
        self.assertEqual(result, 'speech')
        seconds = frames * FRAME / SAMPLE_RATE
        self.assertTrue(2.6 <= seconds <= 3.0, seconds)   # 0.2 + 1.2 speech + 1.3 silence
        self.assertAlmostEqual(len(rec.audio()) / SAMPLE_RATE, seconds, places=2)

    def test_pause_shorter_than_silence_window_continues(self):
        audio = np.concatenate((tone(0.8), quiet(1.1), tone(0.5), quiet(2)))
        result, frames, _ = self.run_recorder(audio)
        self.assertEqual(result, 'speech')
        self.assertGreater(frames * FRAME / SAMPLE_RATE, 3.5)

    def test_no_speech_times_out(self):
        result, frames, _ = self.run_recorder(quiet(9, seed=3))
        self.assertEqual(result, 'no_speech')
        self.assertAlmostEqual(frames * FRAME / SAMPLE_RATE, 6.0, delta=0.1)

    def test_hard_cap_fifteen_seconds(self):
        result, frames, rec = self.run_recorder(tone(22))
        self.assertEqual(result, 'max_length')
        self.assertEqual(len(rec.audio()), 15 * SAMPLE_RATE)

    def test_noise_floor_adapts_to_loud_room(self):
        loud = quiet(8, amp=2000, seed=4)
        result, _, _ = self.run_recorder(loud, noise=quiet(1.5, amp=2000, seed=5))
        self.assertEqual(result, 'no_speech')

    def test_vad_selection(self):
        from lumenos_wakeword.vad import WebrtcVad, make_vad
        self.assertIsInstance(make_vad(C.validate({'request': {'vad': 'energy'}})['request']), EnergyVad)
        try:
            import webrtcvad  # noqa: F401
        except ImportError:
            self.assertIsInstance(make_vad(self.req), EnergyVad)          # auto falls back
            with self.assertRaises(ImportError):
                make_vad(C.validate({'request': {'vad': 'webrtc'}})['request'])
        else:
            self.assertIsInstance(make_vad(self.req), WebrtcVad)

    def test_scrub_zeroes_audio(self):
        _, _, rec = self.run_recorder(np.concatenate((tone(1), quiet(2))))
        chunks = list(rec.chunks)
        rec.scrub()
        self.assertTrue(all(not c.any() for c in chunks))


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class AudioTests(unittest.TestCase):
    def interleaved_s32(self, freq, seconds=1.0, rate=48000):
        t = np.arange(int(seconds * rate)) / rate
        left = (0.25 * np.sin(2 * np.pi * freq * t) * 2**31).astype('<i4')
        right = np.zeros_like(left)
        return np.stack((left, right), axis=1).reshape(-1).tobytes()

    def test_decimate_48k_s32_stereo_channel0(self):
        conv = Converter(48000, 2, 'S32_LE', 0)
        raw = self.interleaved_s32(1000)
        out = np.concatenate([conv.push(raw[i:i + 7777]) for i in range(0, len(raw), 7777)])
        self.assertEqual(len(out), 16000)
        spectrum = np.abs(np.fft.rfft(out[1000:].astype(float)))
        peak_hz = np.argmax(spectrum) * SAMPLE_RATE / len(out[1000:])
        self.assertAlmostEqual(peak_hz, 1000, delta=5)
        self.assertAlmostEqual(np.max(np.abs(out[1000:])), 0.25 * 32768, delta=600)

    def test_out_of_band_tone_is_rejected(self):
        conv = Converter(48000, 2, 'S32_LE', 0)
        out = conv.push(self.interleaved_s32(15000))     # would alias to 1 kHz without the filter
        self.assertLess(np.max(np.abs(out[200:])), 0.25 * 32768 * 0.05)

    def test_other_channel_selected(self):
        conv = Converter(48000, 2, 'S32_LE', 1)
        self.assertFalse(conv.push(self.interleaved_s32(1000)).any())

    def test_framer_and_wav_roundtrip(self):
        frames = list(Framer().push(np.arange(FRAME * 3 + 5, dtype=np.int16)))
        self.assertEqual([len(f) for f in frames], [FRAME] * 3)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'x.wav'
            path.write_bytes(wav_bytes(tone(0.5)))
            self.assertTrue(np.array_equal(read_wav(path), tone(0.5)))


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class BridgeTests(unittest.TestCase):
    def test_unconfigured(self):
        self.assertEqual(N.BridgeClient(bridge_cfg()).send(wav_bytes(tone(1)), 'a' * 16, 0.9), 'not_configured')

    def test_sent_and_metadata_only(self):
        server = StubBridge()
        try:
            client = N.BridgeClient(bridge_cfg(server.url))
            self.assertEqual(client.send(wav_bytes(tone(1.5)), '0123456789abcdef', 0.81), 'sent')
            for _ in range(100):              # the stub logs after it has replied
                if server.entries:
                    break
                time.sleep(0.01)
            entry = server.entries[-1]
            self.assertEqual((entry['result'], entry['rate'], entry['channels'], entry['score']), ('accepted', 16000, 1, '0.810'))
            self.assertAlmostEqual(entry['duration_s'], 1.5, places=2)
        finally:
            server.close()

    def test_timeout_then_backoff_without_retry(self):
        server = StubBridge(delay_s=3)
        try:
            client = N.BridgeClient(bridge_cfg(server.url, timeout_s=1, connect_timeout_s=1, backoff_min_s=30))
            start = time.monotonic()
            self.assertEqual(client.send(wav_bytes(tone(1)), '0123456789abcdef', 0.9), 'failed')
            self.assertLess(time.monotonic() - start, 2.0)
            self.assertEqual(client.send(wav_bytes(tone(1)), '0123456789abcdef', 0.9), 'backoff')
            time.sleep(2.5)
            self.assertEqual(len(server.entries), 1)          # exactly one POST ever reached it
        finally:
            server.close()

    def test_connection_refused_and_backoff_doubles(self):
        now = [0.0]
        client = N.BridgeClient(bridge_cfg('http://127.0.0.1:9/u', backoff_min_s=30, backoff_max_s=100),
                                clock=lambda: now[0])
        calls = []

        def poster(*a, **k):
            calls.append(a)
            raise N.NetError('ConnectionRefusedError')
        client.poster = poster
        delays = []
        for _ in range(4):
            self.assertEqual(client.send(bytearray(b'x'), 'a' * 16, 0.9), 'failed')
            delays.append(client.backoff.delay)
            self.assertEqual(client.send(bytearray(b'x'), 'a' * 16, 0.9), 'backoff')
            now[0] += client.backoff.delay
        self.assertEqual(delays, [30, 60, 100, 100])
        self.assertEqual(len(calls), 4)

    def test_http_error_is_refused_and_token_sent(self):
        server = StubBridge(token='s3cret')
        try:
            client = N.BridgeClient(bridge_cfg(server.url))
            self.assertEqual(client.send(wav_bytes(tone(1)), '0123456789abcdef', 0.9), 'refused')
            client.backoff.success()
            client.token = 's3cret'
            self.assertEqual(client.send(wav_bytes(tone(1)), '0123456789abcdef', 0.9), 'sent')
        finally:
            server.close()

    def test_stub_rejects_wrong_format(self):
        server = StubBridge()
        try:
            client = N.BridgeClient(bridge_cfg(server.url))
            self.assertEqual(client.send(wav_bytes(tone(1), rate=8000), '0123456789abcdef', 0.9), 'refused')
            for _ in range(100):              # the stub logs after it has replied
                if server.entries:
                    break
                time.sleep(0.01)
            self.assertEqual(server.entries[-1]['result'], 'bad_format')
        finally:
            server.close()

    def test_credential_reader(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'lumenos-wakeword.control-key').write_text('abc\n')
            with mock.patch.dict(os.environ, {'CREDENTIALS_DIRECTORY': d}):
                self.assertEqual(N.credential('lumenos-wakeword.control-key'), 'abc')
                self.assertIsNone(N.credential('lumenos-wakeword.bridge-token'))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(N.credential('lumenos-wakeword.control-key'))

    def test_control_toast_payload(self):
        sent = []
        notifier = N.HttpsNotifier({'url': 'https://192.168.1.196:8443/', 'ca_file': None}, key='K',
                                     poster=lambda url, body, headers, **k: sent.append((url, json.loads(bytes(body)), headers)) or (201, b''))
        notifier.toast('Listening…', ttl_s=5)
        notifier.toast('Listening…', ttl_s=5)             # duplicate within 2 s is dropped
        for _ in range(50):
            if sent:
                break
            time.sleep(0.02)
        time.sleep(0.1)
        self.assertEqual(len(sent), 1)
        url, body, headers = sent[0]
        self.assertEqual(url, 'https://192.168.1.196:8443/v1/notify')
        self.assertEqual(body, {'schema': 1, 'id': 'wakeword-status', 'type': 'notify', 'replace': True, 'ttl_s': 5,
                                'source': 'Wake word', 'content': {'text': 'Listening…', 'level': 'info'}})
        self.assertEqual(headers['Authorization'], 'Bearer K')
        self.assertRegex(headers['Idempotency-Key'], r'^ww-[0-9a-f]{24}$')
        # The Display API's own validator accepts it.
        contract = load_tool('lumenos_contract', REPO / 'services/lumenos-control/contract.py')
        self.assertEqual(contract.validate_display(body)['placement'], 'toast')


class WriteGuard:
    """Fail the test on any attempt to create or write a file."""

    def __init__(self):
        self.attempts = []
        self._open, self._os_open = builtins.open, os.open

    def open(self, file, mode='r', *a, **k):
        if any(c in mode for c in 'wax+'):
            self.attempts.append(('open', file, mode))
            raise PermissionError('write blocked by test')
        return self._open(file, mode, *a, **k)

    def os_open(self, path, flags, *a, **k):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC):
            self.attempts.append(('os.open', path, flags))
            raise PermissionError('write blocked by test')
        return self._os_open(path, flags, *a, **k)

    def __enter__(self):
        self.patches = [mock.patch('builtins.open', self.open), mock.patch('os.open', self.os_open),
                        mock.patch('os.mkdir', side_effect=PermissionError('mkdir blocked')),
                        mock.patch('os.rename', side_effect=PermissionError('rename blocked'))]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self.patches:
            p.stop()


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class ServiceTests(unittest.TestCase):
    def make(self, cfg_value=None, hot=(26,), poster=None, spool=None):
        # Synthetic tones are not speech to webrtcvad: pin the deterministic energy VAD.
        cfg = C.validate(dict({'request': {'vad': 'energy'}}, **(cfg_value or {})))
        notifier = N.LogNotifier()
        bridge = N.BridgeClient(cfg['bridge'])
        if poster:
            bridge.poster = poster
        service = WakeWordService(cfg, FakeEngine(hot), notifier, bridge, spool=spool, threaded=False)
        return service, notifier

    def test_trigger_record_post_and_zero_in_normal_mode(self):
        posted = []

        def poster(url, body, headers, **k):
            posted.append((body, len(body), bytes(body[:4])))
            return 202, b'{}'
        service, notifier = self.make({'bridge': {'url': 'https://192.168.1.10/u'}}, poster=poster)
        with WriteGuard() as guard:
            service.run(ArrayCapture(utterance()))
        self.assertEqual(guard.attempts, [])
        kinds = [e[0] for e in service.events]
        self.assertEqual(kinds, ['trigger', 'request', 'bridge'])
        self.assertEqual(service.events[1:], [('request', 'speech'), ('bridge', 'sent')])
        body, size, head = posted[0]
        self.assertEqual(head, b'RIFF')
        self.assertGreater(size, 44 + 2 * SAMPLE_RATE)
        self.assertFalse(any(body), 'request WAV must be zeroed after the POST')
        self.assertEqual([t[1] for t in notifier.sent], [TEXT['listening'], TEXT['sent']])
        self.assertEqual(service.engine.resets, 1)
        self.assertEqual(service.state, 'listen')

    def test_unconfigured_bridge_toasts_and_logs(self):
        service, notifier = self.make()
        with self.assertLogs('lumenos-wakeword', 'WARNING') as logs, WriteGuard() as guard:
            service.run(ArrayCapture(utterance()))
        self.assertEqual(guard.attempts, [])
        self.assertIn(('bridge', 'not_configured'), service.events)
        self.assertIn(TEXT['not_configured'], [t[1] for t in notifier.sent])
        self.assertTrue(any('not configured' in line for line in logs.output))

    def test_false_trigger_without_speech(self):
        audio = np.concatenate((quiet(2.0), tone(0.6), quiet(8, seed=2)))
        service, notifier = self.make(hot=(34,))      # fires as the "wake word" ends
        service.run(ArrayCapture(audio))
        self.assertEqual(service.events[1], ('request', 'no_speech'))
        self.assertEqual(notifier.sent[-1][1], TEXT['no_speech'])

    def test_model_paused_while_recording(self):
        service, _ = self.make(hot=range(26, 200))
        service.run(ArrayCapture(utterance()))
        self.assertEqual(sum(1 for e in service.events if e[0] == 'trigger'), 2)  # once, then again after reset+refractory

    def test_busy_worker_drops_instead_of_queueing(self):
        cfg = C.validate({'bridge': {'url': 'https://192.168.1.10/u'}})
        gate = threading.Event()
        calls = []

        def slow(url, body, headers, **k):
            calls.append(1)
            gate.wait(5)
            return 202, b''
        bridge = N.BridgeClient(cfg['bridge'], poster=slow)
        service = WakeWordService(cfg, FakeEngine(()), N.LogNotifier(), bridge, threaded=True)
        for _ in range(3):
            service._submit((wav_bytes(tone(0.2)), 'a' * 16, 0.9))
            time.sleep(0.1)
        gate.set()
        time.sleep(0.3)
        service.stopping.set()
        self.assertLessEqual(len(calls), 2)
        self.assertIn(('bridge', 'busy'), service.events)

    def test_collect_mode_saves_clip_while_lease_valid(self):
        class Lease:
            def valid(self):
                return True
            def release(self):
                self.released = True
        with tempfile.TemporaryDirectory() as d:
            spool = Spool(Path(d) / 'spool', 10, 10 << 20)
            spool.ensure()
            cfg = C.validate({'request': {'vad': 'energy'}, 'collect': {'enabled': True, 'spool': str(Path(d) / 'spool')}})
            lease = Lease()
            service = WakeWordService(cfg, FakeEngine((26,)), N.LogNotifier(), N.BridgeClient(cfg['bridge']),
                                      spool=spool, lease=lease, threaded=False)
            service.run(ArrayCapture(utterance()))
            clips = list((Path(d) / 'spool/unreviewed').glob('*.wav'))
            self.assertEqual(len(clips), 1)
            self.assertEqual(stat.S_IMODE(clips[0].stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((Path(d) / 'spool').stat().st_mode), 0o700)
            self.assertAlmostEqual(len(read_wav(clips[0])) / SAMPLE_RATE, 2.0, places=1)
            self.assertTrue(lease.released)

    def test_collect_without_lease_is_refused(self):
        from lumenos_wakeword.daemon import CollectRefused
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(CollectRefused):
                self.make({'collect': {'enabled': True, 'spool': str(Path(d) / 's')}}, spool=Spool(Path(d) / 's', 10, 1 << 20))

    def test_collect_flag_off_ignores_spool(self):
        with tempfile.TemporaryDirectory() as d:
            spool = Spool(Path(d), 10, 10 << 20)
            service, notifier = self.make(spool=spool)
            self.assertIsNone(service.spool)


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class SpoolTests(unittest.TestCase):
    def test_limits_label_and_purge(self):
        with tempfile.TemporaryDirectory() as d:
            spool = Spool(Path(d) / 's', 2, 10 << 20)
            spool.ensure()
            a = spool.save('unreviewed', tone(0.5), 'trigger-812')
            b = spool.save('unreviewed', tone(0.5), 'trigger-812')
            self.assertNotEqual(a, b)
            with self.assertRaises(SpoolFull):
                spool.save('unreviewed', tone(0.5), 'x')
            self.assertEqual(spool.label(a.name, 'false_triggers').parent.name, 'false_triggers')
            for bad in ('../x.wav', 'x.wav'):
                with self.assertRaises(ValueError):
                    spool.label(bad, 'positive')
            with self.assertRaises(ValueError):
                spool.label(b.name, 'unreviewed')
            self.assertEqual(len(spool.listing()['unreviewed']), 1)
            self.assertEqual(spool.purge('false_triggers'), 1)
            with self.assertRaises(ValueError):
                spool.save('../etc', tone(0.1), 'x')


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class DataToolTests(unittest.TestCase):
    def test_list_label_and_refusals(self):
        tool = load_tool('wakeword_data', REPO / 'services/lumenos-wakeword/lumenos-wakeword-data')
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / 'wakeword.json'
            cfg.write_text(json.dumps({'collect': {'spool': str(Path(d) / 'spool')}}))
            spool = Spool(Path(d) / 'spool', 10, 10 << 20)
            spool.ensure()
            clip = spool.save('unreviewed', tone(0.5), 'trigger-700')
            with mock.patch('sys.stdout'):
                self.assertEqual(tool.main(['--config', str(cfg), 'list']), 0)
            self.assertEqual(tool.main(['--config', str(cfg), 'label', clip.name, 'positive']), 0)
            self.assertEqual(spool.listing()['positive'], [clip.name])
            if os.geteuid() != 0:
                with mock.patch('sys.stderr'):
                    self.assertEqual(tool.main(['--config', str(cfg), 'record', '--count', '1', '--speaker', 'x']), 2)


if __name__ == '__main__':
    unittest.main()
