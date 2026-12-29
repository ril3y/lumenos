"""First-class voice (voice-first-class-contract.md sections 2, 4, 5): request timing, the
no-truncation guarantee on Riley's real recordings, voice modal states over a fake indicator
adapter (including fail-closed when not visible), the daemon's bridge wait mode, and the voice
bridge's wait-mode replies. Needs numpy only."""
import sys
import argparse
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

from wakeword_support import HAVE_NUMPY, REPO, WAKEWORD_ROOT, load_tool

if HAVE_NUMPY:
    import numpy as np
    from lumenos_wakeword import config as C
    from lumenos_wakeword import daemon as D
    from lumenos_wakeword import net as N
    from lumenos_wakeword.audio import ArrayCapture, read_wav, wav_bytes
    from lumenos_wakeword.engine import FRAME, SAMPLE_RATE
    from lumenos_wakeword.indicator import IndicatorClient, IndicatorUnavailable
    from lumenos_wakeword.vad import EnergyVad, Recorder
    from lumenos_wakeword import voice as VO
    from lumenos_wakeword.voice import VoiceChannel, VoiceSession

REAL = WAKEWORD_ROOT / 'data/real'
RID = '0123456789abcdef'


def tone(seconds, freq=440.0, amp=8000):
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def quiet(seconds, amp=30, seed=0):
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(int(seconds * SAMPLE_RATE)) * amp).astype(np.int16)


CHIME = REPO / 'services/lumenos-media/assets/chime.wav'      # the approved CC-BY-3.0 freedesktop sound


def chime16(gain=0.1):
    """The shipped wake sound as the mic hears it: the asset's own samples, mixed to mono,
    averaged down 48 kHz -> 16 kHz and attenuated through the room. Nothing is synthesized."""
    with wave.open(str(CHIME)) as w:
        channels, rate = w.getnchannels(), w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), '<i2').astype(np.float32)
    x = x.reshape(-1, channels).mean(axis=1)
    factor = rate // SAMPLE_RATE
    x = x[:len(x) // factor * factor].reshape(-1, factor).mean(axis=1)
    return (x * gain).astype(np.int16)


def chime_guard_ms():
    with wave.open(str(CHIME)) as w:
        return int(np.ceil(w.getnframes() / w.getframerate() * 1000)) + 100


def wav_seconds(body):
    with wave.open(io.BytesIO(bytes(body))) as w:
        return w.getnframes() / w.getframerate()


def request_cfg(**over):
    return dict(C.validate({'request': {'vad': 'energy'}})['request'], **over)


# Riley's 2026-12-21 live-test capture (tools outside git) and the old daemon defaults.
OLD = {'max_s': 8.0, 'silence_ms': 800, 'start_timeout_s': 3.0, 'start_guard_ms': 0, 'sound_guard_ms': 0}


def run(rec, audio, exclude_at=None, exclude_ms=0):
    """Feed 80 ms frames; call rec.exclude() on the frame that contains sample exclude_at."""
    for i in range(0, len(audio) - FRAME + 1, FRAME):
        if exclude_at is not None and i <= exclude_at < i + FRAME:
            rec.exclude(exclude_ms)
        result = rec.push(audio[i:i + FRAME])
        if result:
            return result, i + FRAME
    return None, len(audio)


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class ConfigCapsTests(unittest.TestCase):
    def test_new_defaults(self):
        cfg = C.validate({})
        req = cfg['request']
        self.assertEqual((req['start_timeout_s'], req['silence_ms'], req['max_s'], req['preroll_ms']), (6.0, 1300, 15.0, 500))
        self.assertEqual((req['start_guard_ms'], req['sound_guard_ms']), (400, 700))
        self.assertEqual((cfg['bridge']['wait'], cfg['bridge']['timeout_s']), (True, 95.0))
        self.assertEqual(cfg['voice'], {'enabled': True, 'sound': True, 'sound_device': 'speakers'})

    def test_caps_accepted(self):
        C.validate({'request': {'start_timeout_s': 10, 'silence_ms': 3000, 'max_s': 20, 'start_guard_ms': 1000,
                                'sound_guard_ms': 2000}, 'bridge': {'timeout_s': 120, 'wait': False}})

    def test_caps_refused(self):
        bad = [{'request': {'start_timeout_s': 10.5}}, {'request': {'silence_ms': 3001}}, {'request': {'max_s': 20.5}},
               {'request': {'max_s': 0.5}}, {'request': {'start_guard_ms': 1001}}, {'request': {'sound_guard_ms': -1}},
               {'request': {'preroll_ms': 1500, 'max_s': 1}}, {'bridge': {'timeout_s': 121}}, {'bridge': {'wait': 1}},
               {'voice': {'sound': 'yes'}}, {'voice': {'sound_device': '-Dhw'}}, {'voice': {'enabled': None}},
               {'voice': {'unknown': True}}]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(C.ConfigError):
                C.validate(value)

    def test_example_matches_defaults(self):
        example = C.loads((REPO / 'services/lumenos-wakeword/wakeword.example.json').read_bytes())
        for key in ('max_s', 'silence_ms', 'start_timeout_s', 'preroll_ms'):
            self.assertEqual(example['request'][key], C.DEFAULTS['request'][key], key)
        self.assertEqual(example['bridge']['timeout_s'], 95)


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class TimingTests(unittest.TestCase):
    def recorder(self, **over):
        req = request_cfg(**over)
        return Recorder(EnergyVad(req['energy_margin_db']), req, noise=quiet(2))

    def test_slow_talker_is_still_heard(self):
        audio = np.concatenate((quiet(5.5, seed=1), tone(1.0), quiet(2, seed=2)))
        result, at = run(self.recorder(), audio)
        self.assertEqual(result, 'speech')
        result, _ = run(self.recorder(**OLD), audio)
        self.assertEqual(result, 'no_speech')          # what the old 3 s start wait did

    def test_wake_word_tail_cannot_start_the_request(self):
        """Detection fires before "lumen" has ended; then the person pauses for the beep."""
        audio = np.concatenate((tone(0.25), quiet(2.4, seed=1), tone(1.5, 300), quiet(2, seed=2)))
        rec = self.recorder()
        result, at = run(rec, audio)
        self.assertEqual(result, 'speech')
        self.assertGreaterEqual(rec.started_at * 0.02, 2.6)
        self.assertGreaterEqual(at / SAMPLE_RATE, 2.65 + 1.5 + 1.3 - 0.1)
        result, at = run(self.recorder(**OLD), audio)
        self.assertEqual(result, 'speech')
        self.assertLess(at / SAMPLE_RATE, 1.3)          # old: tail + 0.8 s quiet = request over, empty

    def test_wake_sound_cannot_start_the_request(self):
        beep_at = int(1.0 * SAMPLE_RATE)
        chime = chime16(gain=0.5)
        audio = np.concatenate((quiet(1.0, seed=1), chime, quiet(2.0, seed=3), tone(1.5, 300), quiet(2, seed=2)))
        speech_at = 1.0 + len(chime) / SAMPLE_RATE + 2.0
        rec = self.recorder()
        # The channel excludes max(sound_guard_ms, the sound's duration + 100 ms).
        result, at = run(rec, audio, exclude_at=beep_at, exclude_ms=max(700, chime_guard_ms()))
        self.assertEqual(result, 'speech')
        self.assertGreaterEqual(at / SAMPLE_RATE, speech_at + 1.5 + 1.2)
        # Control: the same audio without the exclusion: the sound itself was the "request",
        # over before the person spoke.
        result, at = run(self.recorder(sound_guard_ms=0), audio)
        self.assertEqual(result, 'speech')
        self.assertLess(at / SAMPLE_RATE, speech_at)

    def test_pause_inside_request_and_end_of_speech(self):
        audio = np.concatenate((tone(1.0), quiet(1.2, seed=1), tone(1.0), quiet(3, seed=2)))
        result, at = run(self.recorder(start_guard_ms=0), audio)
        self.assertEqual(result, 'speech')
        self.assertAlmostEqual(at / SAMPLE_RATE, 3.2 + 1.3, delta=0.12)
        audio = np.concatenate((tone(1.0), quiet(1.45, seed=1), tone(1.0), quiet(3, seed=2)))
        result, at = run(self.recorder(start_guard_ms=0), audio)
        self.assertAlmostEqual(at / SAMPLE_RATE, 1.0 + 1.3, delta=0.12)

    def test_max_length_fifteen_seconds_with_preroll(self):
        req = request_cfg()
        rec = Recorder(EnergyVad(), req, preroll=quiet(0.5), noise=quiet(2))
        result, _ = run(rec, tone(25))
        self.assertEqual(result, 'max_length')
        self.assertEqual(len(rec.audio()), 15 * SAMPLE_RATE)
        self.assertTrue(np.array_equal(rec.audio()[:8000], quiet(0.5)))   # pre-roll kept in front


class RealClips:
    """Riley's accepted positive takes (trimmed to their speech span) and room tone."""

    def __init__(self):
        rows = [json.loads(line) for line in (REAL / 'manifest.jsonl').read_text().splitlines() if line.strip()]
        self.pos = [r for r in rows if r['cls'] == 'positive' and r['accepted']]
        self.room = read_wav(REAL / 'background/20261224-riley/bg_quiet_002.wav')
        self.offset = 0

    def clip(self, row):
        audio = read_wav(REAL / row['path'])
        start, end = row['qc']['speech_span']
        return audio[start:min(len(audio), end + 1600)]

    def noise(self, seconds):
        n = int(seconds * SAMPLE_RATE)
        out = self.room[self.offset:self.offset + n]
        self.offset += n
        return out

    def long_request(self, gaps=(0.9, 1.1, 1.0, 1.2)):
        """Five takes back to back with natural pauses of 0.9-1.2 s: about 8 s, longer than the
        old 8 s cap, with pauses longer than the old 0.8 s end-of-speech window."""
        parts = []
        for k, row in enumerate(self.pos[1:6]):
            parts.append(self.clip(row))
            if k < len(gaps):
                parts.append(self.noise(gaps[k]))
        return np.concatenate(parts)

    def session(self, beep_after_s, pause_s, tail_frames=2):
        """2 s room tone, "hey lumen" (detection tail_frames before it ends), the wake sound
        after beep_after_s, a pause, the long request, 3 s of room tone. Returns the audio, the
        detection frame number (1-based, as FakeEngine counts), the beep offset and the end of
        the request, both in samples after detection."""
        ring = self.noise(2.0)
        wake = self.clip(self.pos[0])
        wake = wake[:len(wake) // FRAME * FRAME]
        before = np.concatenate((ring, wake[:len(wake) - tail_frames * FRAME]))
        after = [wake[len(wake) - tail_frames * FRAME:], self.noise(beep_after_s)]
        beep_at = sum(len(a) for a in after)
        request = self.long_request()
        after += [chime16(), self.noise(pause_s)]
        request_end = sum(len(a) for a in after) + len(request)
        after += [request, self.noise(3.0)]
        hot = len(before) // FRAME
        return np.concatenate([before] + after), hot, beep_at, request_end, len(request)


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
@unittest.skipUnless((REAL / 'manifest.jsonl').is_file(), 'real recordings not present (LUMENOS_WAKEWORD_ROOT)')
class LongUtteranceTests(unittest.TestCase):
    """The no-truncation guarantee, on real speech with natural pauses."""

    def recorder_run(self, req, audio, hot, beep_at):
        pre = int(req['preroll_ms'] * SAMPLE_RATE / 1000)
        start = hot * FRAME
        rec = Recorder(EnergyVad(req['energy_margin_db']), req, preroll=audio[start - pre:start], noise=audio[start - 2 * SAMPLE_RATE:start])
        result, _ = run(rec, audio[start:], exclude_at=beep_at if req['sound_guard_ms'] else None,
                        exclude_ms=req['sound_guard_ms'])
        return result, len(rec.audio()) - pre

    def test_nothing_is_cut(self):
        req = request_cfg()
        for beep_after in (0.3, 1.2):                    # control ACK fast / slow
            for pause in (0.4, 1.5, 2.5):                # person starts talking quickly / slowly
                with self.subTest(beep_after=beep_after, pause=pause):
                    clips = RealClips()
                    audio, hot, beep_at, request_end, request_len = clips.session(beep_after, pause)
                    self.assertGreater(request_len / SAMPLE_RATE, 7.5)
                    result, captured = self.recorder_run(req, audio, hot, beep_at)
                    self.assertEqual(result, 'speech')
                    self.assertGreaterEqual(captured, request_end, 'request truncated')

    def test_old_defaults_cut_it_root_cause(self):
        """Documents the bug Riley hit: the wake-word tail started the 'request', then the 0.8 s
        end-of-speech window closed it before he spoke (his three 1.44 s captures)."""
        req = request_cfg(**OLD)
        clips = RealClips()
        audio, hot, beep_at, request_end, _ = clips.session(0.3, 1.5)
        result, captured = self.recorder_run(req, audio, hot, beep_at)
        self.assertEqual(result, 'speech')
        self.assertLess(captured / SAMPLE_RATE, 2.0)
        self.assertLess(captured, request_end)

    def test_through_the_service_the_posted_wav_holds_everything(self):
        clips = RealClips()
        audio, hot, _, request_end, _ = clips.session(0.3, 1.5)
        posted = []

        def poster(url, body, headers, **k):
            posted.append((wav_seconds(body), dict(headers)))
            return 200, json.dumps({'status': 'answered', 'request_id': headers['X-Lumen-Request-Id'],
                                    'transcript': 'x', 'reason': None}).encode()
        harness = VoiceHarness(self, poster=poster, hot=(hot,))
        harness.service.run(ArrayCapture(audio))
        self.assertEqual(len(posted), 1)
        seconds, headers = posted[0]
        self.assertEqual(headers['X-Lumen-Wait'], '1')
        self.assertGreaterEqual(seconds, 0.5 + request_end / SAMPLE_RATE)
        self.assertLessEqual(seconds, 15.0)


class FakeIndicator:
    """control's indicator adapter: AF_UNIX, one JSON line each way, scripted replies."""

    def __init__(self, reply=None, delay_s=0.0):
        self.dir = tempfile.TemporaryDirectory()
        self.path = str(Path(self.dir.name) / 'wakeword.sock')
        self.reply = reply or (lambda req: {'ok': True, 'visible': True})
        self.delay_s = delay_s
        self.requests = []
        self.log = None                     # shared ordered log (requests and sounds)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        self.sock.listen(16)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                data = b''
                while b'\n' not in data:
                    chunk = conn.recv(8192)
                    if not chunk:
                        break
                    data += chunk
                if not data:
                    continue
                req = json.loads(data)
                assert len(data) <= 4096
                self.requests.append(req)
                if self.log is not None:
                    self.log.append(('voice', req.get('state')))
                if self.delay_s:
                    time.sleep(self.delay_s)
                conn.sendall(json.dumps(self.reply(req)).encode() + b'\n')

    def client(self):
        return IndicatorClient(self.path, os.getuid())

    def close(self):
        self.sock.close()
        self.dir.cleanup()


class FakeEngine:
    def __init__(self, hot_frames, score=0.9):
        self.hot, self.score, self.n, self.resets = set(hot_frames), score, 0, 0

    def process(self, frame):
        self.n += 1
        return self.score if self.n in self.hot else 0.01

    def reset(self):
        self.resets += 1


def wake_then(request_audio, pause_s=1.0):
    """Room tone, the wake word stand-in (detection at frame 26), the wake sound, a pause, the request."""
    return np.concatenate((quiet(2.0), tone(0.6), chime16(), quiet(pause_s, seed=4), request_audio, quiet(3, seed=5)))


class VoiceHarness:
    """A WakeWordService wired to a fake indicator adapter and a scripted bridge poster."""

    def __init__(self, test, *, reply=None, poster=None, hot=(26,), cfg=None, channel_threaded=False):
        self.indicator = FakeIndicator(reply)
        test.addCleanup(self.indicator.close)
        self.log = []
        self.indicator.log = self.log
        self.sounds = 0
        self.posted = []
        self.cfg = C.validate(cfg or {'request': {'vad': 'energy'}, 'bridge': {'url': 'https://192.168.1.10/u'}})
        bridge = N.BridgeClient(self.cfg['bridge'])

        def default_poster(url, body, headers, **k):
            return 200, json.dumps({'status': 'answered', 'request_id': headers['X-Lumen-Request-Id'],
                                    'transcript': 'what time is it', 'reason': None}).encode()

        def record_poster(url, body, headers, **k):
            self.posted.append((url, wav_seconds(body), dict(headers)))
            self.log.append(('post', headers['X-Lumen-Request-Id']))
            return (poster or default_poster)(url, body, headers, **k)
        bridge.poster = record_poster
        holder = {}
        harness = self

        class Sound:
            # Stands in for WakeSound (never runs aplay): counts plays; the real guard length.
            guard_ms = chime_guard_ms()

            def __call__(self):
                return harness.sound()
        self.channel = VoiceChannel(self.indicator.client(), sound=Sound(),
                                    sound_guard_ms=self.cfg['request']['sound_guard_ms'],
                                    clock=lambda: holder['service'].frames * FRAME / SAMPLE_RATE,
                                    threaded=channel_threaded)
        self.notifier = N.LogNotifier()
        self.service = D.WakeWordService(self.cfg, FakeEngine(hot), self.notifier, bridge, threaded=False,
                                         voice=self.channel)
        holder['service'] = self.service

    def sound(self):
        self.sounds += 1
        self.log.append(('sound', None))

    def states(self):
        return [r['state'] for r in self.indicator.requests]


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class VoiceStateTests(unittest.TestCase):
    def test_full_sequence_answered(self):
        h = VoiceHarness(self)
        h.service.run(ArrayCapture(wake_then(np.concatenate((tone(1.2, 300), quiet(0.9, seed=7), tone(1.0, 350))))))
        states = h.states()
        self.assertEqual(states[:2], ['wake', 'listening'])
        self.assertEqual(states[-2:], ['thinking', 'answered'])
        self.assertTrue(set(states[2:-2]) <= {'listening'})
        # Sound once, after the wake state was confirmed visible, before anything else.
        self.assertEqual(h.sounds, 1)
        self.assertEqual(h.log[:3], [('voice', 'wake'), ('sound', None), ('voice', 'listening')])
        # One request id everywhere, the same one the bridge received.
        rid = h.posted[0][2]['X-Lumen-Request-Id']
        self.assertEqual({r['request_id'] for r in h.indicator.requests}, {rid})
        self.assertEqual(h.log.index(('post', rid)), len(h.log) - 2)        # thinking before the POST
        reqs = h.indicator.requests
        self.assertEqual(reqs[-1]['text'], 'what time is it')
        for r in reqs:
            self.assertEqual((r['schema'], r['op']), (1, 'voice'))
            self.assertTrue(1 <= r['ttl_s'] <= 90)
            self.assertTrue('level' not in r or r['state'] == 'listening' and 0 <= r['level'] <= 1)
        # Level updates: at most 10 per second of audio.
        levels = [r for r in reqs if 'level' in r]
        self.assertGreater(len(levels), 3)
        listening_s = (len(levels) + 1) / 10.0
        self.assertLessEqual(len(levels), 10 * listening_s)
        self.assertEqual(h.notifier.sent, [])                # the modal replaces the toasts
        self.assertIn(('bridge', 'answered'), h.service.events)

    def test_level_rate_is_at_most_ten_per_second(self):
        h = VoiceHarness(self)
        h.service.run(ArrayCapture(wake_then(tone(6.0, 300))))
        levels = [r for r in h.indicator.requests if 'level' in r]
        # About 6.6 s of listening (pause + request + end window) on the audio clock.
        self.assertLessEqual(len(levels), 10 * 8.5)
        self.assertGreaterEqual(len(levels), 6.5 * 5)

    def not_visible(self, reply):
        h = VoiceHarness(self, reply=reply)
        h.service.run(ArrayCapture(wake_then(tone(1.5, 300))))
        self.assertEqual(h.states(), ['wake'])                # nothing after the refused wake
        self.assertEqual(h.sounds, 0)
        self.assertEqual(h.posted, [])
        self.assertIn(('request', 'not_visible'), h.service.events)
        self.assertEqual(h.service.state, 'listen')
        self.assertFalse(h.service.inflight.is_set())

    def test_not_visible_no_sound_no_capture(self):
        self.not_visible(lambda req: {'ok': False, 'error': 'indicator_not_visible'})

    def test_visible_false_is_not_visible(self):
        self.not_visible(lambda req: {'ok': True, 'visible': False})

    def test_invalid_reply_is_not_visible(self):
        self.not_visible(lambda req: {'ok': True, 'visible': True, 'extra': 1})

    def test_adapter_gone_is_not_visible(self):
        h = VoiceHarness(self)
        h.indicator.close()
        h.service.run(ArrayCapture(wake_then(tone(1.5, 300))))
        self.assertEqual((h.sounds, h.posted), (0, []))
        self.assertIn(('request', 'not_visible'), h.service.events)

    def test_listening_refused_mid_capture_stops_it(self):
        seen = []

        def reply(req):
            seen.append(req['state'])
            if 'level' in req and len(seen) > 6:
                return {'ok': False, 'error': 'indicator_not_visible'}
            return {'ok': True, 'visible': True}
        h = VoiceHarness(self, reply=reply)
        h.service.run(ArrayCapture(wake_then(tone(4.0, 300))))
        self.assertEqual(h.posted, [])
        self.assertIn(('request', 'not_visible'), h.service.events)

    def test_no_speech_shows_error(self):
        h = VoiceHarness(self)
        h.service.run(ArrayCapture(np.concatenate((quiet(2.0), tone(0.6), quiet(8, seed=2)))))
        self.assertEqual(h.states()[:2], ['wake', 'listening'])
        self.assertEqual(h.states()[-1], 'error')
        self.assertEqual(h.indicator.requests[-1]['text'], "Didn't catch that")
        self.assertEqual(h.posted, [])

    def test_outcomes_map_to_modal(self):
        cases = {
            'not_understood': (200, {'status': 'not_understood', 'reason': 'empty'}, 'error', "Didn't catch that"),
            'busy': (200, {'status': 'busy'}, 'error', 'Hermes is busy with another request'),
            'error': (200, {'status': 'error', 'reason': 'exit 1'}, 'error', "Hermes didn't answer"),
            'legacy': (202, {'status': 'accepted'}, 'idle', None),
            'http429': (429, {'error': 'busy'}, 'error', 'Hermes is busy with another request'),
            'http500': (500, {}, 'error', D.TEXT['refused']),
            'wrong_id': (200, {'status': 'answered', 'request_id': 'f' * 16}, 'error', "Hermes didn't answer"),
        }
        for name, (status, body, state, text) in cases.items():
            with self.subTest(name):
                def poster(url, wav, headers, status=status, body=body, **k):
                    value = dict({'request_id': headers['X-Lumen-Request-Id'], 'transcript': None, 'reason': None}, **body)
                    return status, json.dumps(value).encode()
                h = VoiceHarness(self, poster=poster)
                h.service.run(ArrayCapture(wake_then(tone(1.5, 300))))
                self.assertEqual(len(h.posted), 1)
                last = h.indicator.requests[-1]
                self.assertEqual((last['state'], last.get('text')), (state, text))

    def test_network_failure_maps_to_error(self):
        def poster(*a, **k):
            raise N.NetError('timeout')
        h = VoiceHarness(self, poster=poster)
        h.service.run(ArrayCapture(wake_then(tone(1.5, 300))))
        self.assertEqual(h.indicator.requests[-1]['text'], D.TEXT['failed'])

    def test_wake_ignored_while_answering(self):
        h = VoiceHarness(self)
        h.service.inflight.set()
        h.service.run(ArrayCapture(wake_then(tone(1.5, 300))))
        self.assertIn(('trigger_ignored', 'busy'), h.service.events)
        self.assertEqual((h.states(), h.posted, h.sounds), ([], [], 0))

    def test_threaded_channel_slow_ack(self):
        """The real (threaded) channel: the capture is never blocked by a slow adapter, and the
        bridge worker waits for the wake decision before sending."""
        h = VoiceHarness(self, channel_threaded=True)
        h.indicator.delay_s = 0.3
        start = time.monotonic()
        audio = wake_then(tone(1.5, 300))
        # listen_once keeps the channel open (run() closes it, and close() is terminal: queued
        # and late states after close are discarded, see test_wakeword_voice_safety).
        self.addCleanup(h.service.voice.close)
        h.service.listen_once(ArrayCapture(audio))
        self.assertEqual(len(h.posted), 1)
        deadline = time.monotonic() + 5
        while 'answered' not in h.states() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(h.states()[0], 'wake')
        self.assertEqual(h.states()[-1], 'answered')
        self.assertEqual(h.sounds, 1)
        self.assertLess(h.log.index(('sound', None)), h.log.index(('post', h.posted[0][2]['X-Lumen-Request-Id'])))
        self.assertLess(time.monotonic() - start, 6)

    def test_undecided_wake_is_never_sent(self):
        h = VoiceHarness(self)
        session = VoiceSession(RID)                    # wake never answered
        with mock.patch.object(D, 'WAKE_DECISION_S', 0.1):
            h.service._deliver(wav_bytes(tone(1)), RID, 0.9, session)
        self.assertEqual(h.posted, [])
        self.assertIn(('bridge', 'not_visible'), h.service.events)

    def test_heartbeat_refreshes_ttl(self):
        now = [0.0]
        ind = FakeIndicator()
        self.addCleanup(ind.close)
        channel = VoiceChannel(ind.client(), clock=lambda: now[0], threaded=False)
        session = channel.begin(RID, None, 26)
        channel.state(session, 'thinking')
        self.assertEqual([r['state'] for r in ind.requests], ['wake', 'listening', 'thinking'])
        channel._heartbeat()
        self.assertEqual(len(ind.requests), 3)
        now[0] += 10.5                                  # thinking ttl 30 -> refresh after 10 s
        channel._heartbeat()
        self.assertEqual(ind.requests[-1]['state'], 'thinking')
        channel.state(session, 'answered')
        now[0] += 100
        channel._heartbeat()
        self.assertEqual([r['state'] for r in ind.requests][-1], 'answered')
        self.assertEqual(len(ind.requests), 5)

    def test_client_validation(self):
        ind = FakeIndicator()
        self.addCleanup(ind.close)
        client = ind.client()
        with self.assertRaises(ValueError):
            client.voice('talking', RID, ttl_s=5)
        with self.assertRaises(ValueError):
            client.voice('wake', 'XYZ', ttl_s=5)
        with self.assertRaises(ValueError):
            client.voice('thinking', RID, ttl_s=5, level=0.5)
        client.voice('error', RID, ttl_s=500, text='a\nb\x00' + 'x' * 400)
        sent = ind.requests[-1]
        self.assertEqual(sent['ttl_s'], 90)
        self.assertEqual(len(sent['text']), 200)
        self.assertTrue(sent['text'].startswith('a b '))


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class BridgeWaitClientTests(unittest.TestCase):
    def client(self, status, body, wait=True):
        cfg = C.validate({'bridge': {'url': 'https://192.168.1.10/u', 'wait': wait}})['bridge']
        seen = []

        def poster(url, wav, headers, **k):
            seen.append((headers, k))
            return status, body if isinstance(body, bytes) else json.dumps(body).encode()
        return N.BridgeClient(cfg, poster=poster), seen

    def test_wait_header_and_timeout(self):
        client, seen = self.client(200, {'status': 'answered', 'request_id': RID, 'transcript': 'hi', 'reason': None})
        self.assertEqual(client.deliver(bytearray(b'x'), RID, 0.5), ('answered', {'status': 'answered', 'request_id': RID,
                                                                                  'transcript': 'hi', 'reason': None}))
        self.assertEqual(seen[0][0]['X-Lumen-Wait'], '1')
        self.assertEqual(seen[0][1]['timeout'], 95.0)
        client, seen = self.client(202, {'status': 'accepted'}, wait=False)
        self.assertEqual(client.send(bytearray(b'x'), RID, 0.5), 'sent')
        self.assertNotIn('X-Lumen-Wait', seen[0][0])

    def test_reply_shapes(self):
        ok = {'request_id': RID, 'transcript': None, 'reason': None}
        cases = [
            (200, dict(ok, status='not_understood'), 'not_understood'),
            (200, dict(ok, status='busy'), 'busy'),
            (200, dict(ok, status='error', reason='x' * 120), 'error'),
            (200, dict(ok, status='answered', transcript='y' * 301), 'bad_reply'),
            (200, dict(ok, status='done'), 'bad_reply'),
            (200, dict(ok, status='answered', request_id='a' * 16), 'bad_reply'),
            (200, b'not json', 'bad_reply'),
            (202, {'status': 'accepted', 'request_id': RID}, 'sent'),       # older bridge
            (429, {'error': 'busy'}, 'bridge_busy'),
            (500, {}, 'refused'),
        ]
        for status, body, outcome in cases:
            with self.subTest(status=status, body=body):
                client, _ = self.client(status, body)
                self.assertEqual(client.send(bytearray(b'x'), RID, 0.5), outcome)
                self.assertEqual(client.backoff.blocked(), outcome == 'refused')


class FakeSTT:
    device = 'fake'

    def __init__(self, text='what time is it', quality='ok'):
        self.text, self.quality = text, quality

    def transcribe(self, pcm):
        return self.text, self.quality


class FakeCards:
    def __init__(self):
        self.shown = []

    def show(self, title, body, ttl=60, deadline=None):
        if deadline is not None and time.monotonic() >= deadline:
            return False
        self.shown.append((title, body))
        return True


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class VoiceBridgeWaitTests(unittest.TestCase):
    """tools/voice-bridge/voice-bridge.py over real HTTP, driven by the daemon's BridgeClient."""

    @classmethod
    def setUpClass(cls):
        cls.vb = load_tool('voice_bridge', REPO / 'tools/voice-bridge/voice-bridge.py')

    def serve(self, stt=None, hermes=None, wait_limit_s=5.0):
        args = argparse.Namespace(debug=False, answer_by='bridge', hermes_timeout=120, answer_ttl=60)
        cards = FakeCards()
        calls = []

        def default_hermes(a, prompt):
            calls.append(prompt)
            return 'It is three o\'clock.', 'ok', 1
        bridge = self.vb.Bridge(args, stt or FakeSTT(), cards, hermes=hermes or default_hermes)
        server = self.vb.ThreadingHTTPServer(('127.0.0.1', 0), self.vb.make_handler(bridge, '/utterance', 'tok', wait_limit_s))
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = 'http://127.0.0.1:%d/utterance' % server.server_address[1]
        return bridge, cards, url, calls

    def client(self, url, wait=True):
        cfg = C.validate({'bridge': {'url': url, 'allow_plaintext': True, 'wait': wait, 'timeout_s': 10}})['bridge']
        client = N.BridgeClient(cfg)
        client.token = 'tok'
        return client

    def test_answered_shows_only_the_answer_card(self):
        bridge, cards, url, calls = self.serve()
        outcome, reply = self.client(url).deliver(wav_bytes(tone(2)), RID, 0.8)
        self.assertEqual(outcome, 'answered')
        self.assertEqual(reply, {'status': 'answered', 'request_id': RID, 'transcript': 'what time is it', 'reason': None})
        self.assertEqual(cards.shown, [('Hermes', "It is three o'clock.")])   # no "Asking Hermes", no "You said"
        self.assertIn('<<<what time is it>>>', calls[0])

    def test_legacy_202_keeps_the_stage_cards(self):
        bridge, cards, url, _ = self.serve()
        self.assertEqual(self.client(url, wait=False).send(wav_bytes(tone(2)), RID, 0.8), 'sent')
        deadline = time.monotonic() + 5
        while len(cards.shown) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(cards.shown[0], ('Asking Hermes…', 'You said: **what time is it**'))
        self.assertEqual(cards.shown[1][0], 'Hermes')
        self.assertIn('_You said: what time is it_', cards.shown[1][1])

    def test_not_understood(self):
        _, cards, url, calls = self.serve(stt=FakeSTT('', 'empty'))
        outcome, reply = self.client(url).deliver(wav_bytes(tone(2)), RID, 0.8)
        self.assertEqual((outcome, reply['reason']), ('not_understood', 'empty'))
        self.assertEqual((cards.shown, calls), ([], []))

    def test_busy(self):
        bridge, cards, url, _ = self.serve()
        bridge.busy.acquire()
        try:
            self.assertEqual(self.client(url).send(wav_bytes(tone(2)), RID, 0.8), 'busy')
            self.assertEqual(self.client(url, wait=False).send(wav_bytes(tone(2)), RID, 0.8), 'bridge_busy')
        finally:
            bridge.busy.release()
        self.assertEqual(cards.shown, [])

    def test_hermes_error(self):
        _, cards, url, _ = self.serve(hermes=lambda a, p: (None, 'exit 1: model offline', None))
        outcome, reply = self.client(url).deliver(wav_bytes(tone(2)), RID, 0.8)
        self.assertEqual(outcome, 'error')
        self.assertEqual(reply['reason'], 'exit 1: model offline')
        self.assertEqual(cards.shown, [])

    def test_wait_limit_cancels_and_suppresses_late_answer(self):
        def slow(a, p):
            time.sleep(0.6)
            return 'Late answer.', 'ok', 1
        bridge, cards, url, _ = self.serve(hermes=slow, wait_limit_s=0.2)
        outcome, reply = self.client(url).deliver(wav_bytes(tone(2)), RID, 0.8)
        self.assertEqual(outcome, 'error')
        self.assertEqual(reply['reason'], 'request deadline exceeded')
        deadline = time.monotonic() + 3
        while bridge.busy.locked() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(bridge.busy.locked())
        self.assertEqual(cards.shown, [])

    def test_completed_request_retry_reuses_result(self):
        _, cards, url, calls = self.serve()
        audio = wav_bytes(tone(1))
        first = self.client(url).deliver(audio, RID, 0.8)
        second = self.client(url).deliver(audio, RID, 0.8)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(cards.shown), 1)

    def test_inflight_retry_joins_one_turn(self):
        entered, release = threading.Event(), threading.Event()
        calls = []

        def slow(a, p):
            calls.append(p)
            entered.set()
            release.wait(2)
            return 'Once.', 'ok', 1
        _, cards, url, _ = self.serve(hermes=slow)
        audio = wav_bytes(tone(1))
        replies = []
        first = threading.Thread(target=lambda: replies.append(self.client(url).deliver(audio, RID, 0.8)))
        first.start()
        self.assertTrue(entered.wait(2))
        second = threading.Thread(target=lambda: replies.append(self.client(url).deliver(audio, RID, 0.8)))
        second.start()
        release.set()
        first.join(3)
        second.join(3)
        self.assertEqual(len(replies), 2)
        self.assertEqual(replies[0], replies[1])
        self.assertEqual((len(calls), len(cards.shown)), (1, 1))

    def test_request_id_cannot_be_reused_with_other_audio(self):
        import http.client
        from urllib.parse import urlsplit
        _, _, url, calls = self.serve()
        self.client(url).deliver(wav_bytes(tone(1)), RID, 0.8)
        u = urlsplit(url)
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
        conn.request('POST', u.path, body=bytes(wav_bytes(tone(1, freq=200))),
                     headers={'Content-Type': 'audio/wav', 'X-Lumen-Request-Id': RID,
                              'Authorization': 'Bearer tok', 'X-Lumen-Wait': '1'})
        response = conn.getresponse()
        response.read()
        conn.close()
        self.assertEqual(response.status, 409)
        self.assertEqual(len(calls), 1)

    def test_result_cache_is_bounded_and_expires(self):
        bridge, _, _, _ = self.serve()
        for i in range(self.vb.RESULT_CACHE_SIZE + 3):
            rid = '%016x' % i
            job, fresh = bridge.admit(rid, 'audio', time.monotonic() + 2)
            self.assertTrue(fresh)
            job.finish({'status': 'answered'})
            bridge.busy.release()
        self.assertEqual(len(bridge.jobs), self.vb.RESULT_CACHE_SIZE)
        job.finished_at -= self.vb.RESULT_TTL_S + 1
        retry, fresh = bridge.admit(rid, 'audio', time.monotonic() + 2)
        self.assertTrue(fresh)
        self.assertIsNot(retry, job)
        bridge.busy.release()

    def test_deadline_after_stt_prevents_model_and_card(self):
        class SlowSTT(FakeSTT):
            def transcribe(self, pcm):
                time.sleep(0.15)
                return super().transcribe(pcm)
        bridge, cards, url, calls = self.serve(stt=SlowSTT(), wait_limit_s=0.05)
        result = self.client(url).deliver(wav_bytes(tone(1)), RID, 0.8)
        self.assertEqual(result[0], 'error')
        time.sleep(0.2)
        self.assertEqual((calls, cards.shown), ([], []))
        self.assertFalse(bridge.busy.locked())

    def test_already_expired_upload_does_not_start_stt(self):
        stt = mock.Mock(device='fake')
        bridge, cards, _, calls = self.serve(stt=stt)
        job, fresh = bridge.admit(RID, 'audio', time.monotonic() - 1)
        self.assertTrue(fresh)
        result = bridge.handle({'request_id': RID, '_t': time.monotonic()}, np.zeros(100, np.int16), True, job)
        self.assertEqual(result['reason'], 'request deadline exceeded')
        stt.transcribe.assert_not_called()
        self.assertEqual((cards.shown, calls), ([], []))

    def test_cpu_stt_default_and_deadline_flags(self):
        args = self.vb.argument_parser().parse_args([])
        self.assertEqual((args.stt_device, args.request_timeout, args.hermes_profile), ('cpu', 88.0, 'voice'))
        selected = self.vb.argument_parser().parse_args(['--stt-device', 'cuda', '--gpu', '1', '--hermes-timeout', '40'])
        self.assertEqual((selected.stt_device, selected.gpu, selected.request_timeout), ('cuda', 1, 40))
        with self.assertRaises(argparse.ArgumentTypeError):
            self.vb.timeout_seconds('120')

    def test_gateway_creation_freezes_narrow_policy(self):
        import asyncio
        helper = load_tool('voice_gateway_create', REPO / 'tools/voice-bridge/hermes-gateway-control.py')
        client = mock.Mock()
        contract = {'session_create': {'parameters': ['title', 'toolsets', 'reasoning', 'max_turns', 'cwd'],
                                       'sources': ['oneshot']}}
        client.rpc = mock.AsyncMock(side_effect=[RuntimeError('not_found'), contract, {'stored_session_id': 'new'}])
        self.assertEqual(asyncio.run(helper.control(client, 'ensure', 'house', '/workspace'))['status'], 'ready')
        self.assertEqual(client.rpc.call_args.args, ('session.create',))
        policy = client.rpc.call_args.kwargs
        self.assertEqual((policy['toolsets'], policy['max_turns'], policy['reasoning']), (['mirror'], 4, 'none'))
        self.assertNotIn('yolo', policy)
        client.rpc = mock.AsyncMock(side_effect=[RuntimeError('not_found'), {'session_create': {'parameters': []}}])
        with self.assertRaisesRegex(RuntimeError, 'cannot freeze'):
            asyncio.run(helper.control(client, 'ensure', 'house', '/workspace'))

    def test_hermes_deadline_stops_only_its_group_and_never_guesses_a_gateway_turn(self):
        args = self.vb.argument_parser().parse_args([])
        args._job = self.vb.RequestJob(RID, 'audio', time.monotonic() + 1)
        proc = mock.Mock(pid=123456, returncode=-15)
        proc.communicate.side_effect = [self.vb.subprocess.TimeoutExpired('fake-hermes', 1), ('', '')]
        with mock.patch.object(self.vb.subprocess, 'Popen', return_value=proc) as popen, \
                mock.patch.object(self.vb.os, 'killpg') as kill, \
                mock.patch.object(self.vb, 'gateway_control', return_value={'status': 'interrupted'}) as control:
            text, reason, _ = self.vb._hermes_once(args, [], 'Synthetic prompt.')
        self.assertIsNone(text)
        self.assertEqual(reason, 'request deadline exceeded')
        self.assertTrue(args._job.cancelled.is_set())
        self.assertTrue(all(call.args[0] == proc.pid for call in kill.call_args_list))
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[1:5], ['--profile', 'voice', '--reasoning', 'none'])
        self.assertEqual(cmd[cmd.index('-t') + 1], 'mirror')
        self.assertNotIn('--yolo', cmd)
        self.assertTrue(popen.call_args.kwargs['env']['HERMES_HOME'].endswith('/profiles/voice'))
        control.assert_not_called()   # no receipt for this turn: a gateway interrupt would target a guess

    def test_turn_requires_owned_idle_session_and_records_next_generation(self):
        args = self.vb.argument_parser().parse_args([])
        with mock.patch.object(self.vb, 'validate_voice_policy'), \
                mock.patch.object(self.vb, '_hermes_once', return_value=('Once.', 'ok', {'api_calls': 1})) as once, \
                mock.patch.object(self.vb, 'gateway_control',
                                  return_value={'status': 'ready', 'generation': 7, 'state': 'idle'}) as control:
            self.assertEqual(self.vb.run_hermes(args, 'Fixture'), ('Once.', 'ok', 1))
        control.assert_called_once_with(args, 'ensure')
        self.assertFalse(hasattr(args, '_expected_generation'))
        self.assertEqual(once.call_args.args[1], ['--continue', 'house'])
        for state, reason in (({'status': 'session_not_owned'}, 'not created by this bridge'),
                              ({'status': 'control_failed'}, 'could not be frozen'),
                              ({'status': 'ready', 'generation': 7, 'state': 'running'}, 'busy'),
                              ({'status': 'ready', 'state': None}, 'busy'),
                              ({'status': 'ready'}, 'busy')):
            with mock.patch.object(self.vb, 'validate_voice_policy'), \
                    mock.patch.object(self.vb, '_hermes_once') as once, \
                    mock.patch.object(self.vb, 'gateway_control', return_value=state):
                text, why, _ = self.vb.run_hermes(args, 'Fixture')
            self.assertIsNone(text)
            self.assertIn(reason, why)
            once.assert_not_called()

    def test_created_session_is_recorded_and_passed_as_owned(self):
        with tempfile.TemporaryDirectory() as directory:
            args = self.vb.argument_parser().parse_args(['--state-dir', directory, '--hermes-python', sys.executable])
            done = lambda out: mock.Mock(stdout=json.dumps(out))
            with mock.patch.object(self.vb.subprocess, 'run',
                                   return_value=done({'status': 'ready', 'created': True, 'session_id': 'voice-1',
                                                      'generation': 0, 'state': 'idle'})) as run:
                self.vb.gateway_control(args, 'ensure')
            self.assertNotIn('--owned', run.call_args.args[0])
            self.assertEqual(self.vb.owned_session(args), 'voice-1')
            self.assertEqual(oct(Path(directory, 'voice-session.json').stat().st_mode & 0o777), '0o600')
            with mock.patch.object(self.vb.subprocess, 'run', return_value=done({'status': 'ready', 'state': 'idle'})) as run:
                self.vb.gateway_control(args, 'ensure')
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[cmd.index('--owned') + 1], 'voice-1')
            self.assertNotIn('--generation', cmd)
            other = self.vb.argument_parser().parse_args(['--state-dir', directory, '--session', 'kitchen'])
            self.assertIsNone(self.vb.owned_session(other), 'a record for another title is not used')

    def test_foreign_turn_after_ensure_is_never_interrupted(self):
        """Another client claims the session between ensure (idle) and this CLI's turn; this
        request then expires. The bridge must stop only its own process and send nothing to the
        gateway that could land on the foreign turn."""
        args = self.vb.argument_parser().parse_args([])
        args._job = self.vb.RequestJob(RID, 'audio', time.monotonic() + 1)
        proc = mock.Mock(pid=4242, returncode=-15)
        proc.communicate.side_effect = [self.vb.subprocess.TimeoutExpired('fake-hermes', 1), ('', '')]
        sent = []
        fake = lambda a, action, *rest: (sent.append((action, rest)) or
                                         {'status': 'ready', 'generation': 7, 'state': 'idle'})
        with mock.patch.object(self.vb, 'validate_voice_policy'), \
                mock.patch.object(self.vb, 'gateway_control', side_effect=fake), \
                mock.patch.object(self.vb.subprocess, 'Popen', return_value=proc), \
                mock.patch.object(self.vb.os, 'killpg'):
            # the foreign client's turn (generation 8) starts here, before ours is accepted
            text, reason, _ = self.vb.run_hermes(args, 'Fixture')
        self.assertIsNone(text)
        self.assertEqual(reason, 'request deadline exceeded')
        self.assertEqual(sent, [('ensure', ())], 'only the metadata check, no interrupt of any generation')
        helper = load_tool('voice_gateway_no_interrupt', REPO / 'tools/voice-bridge/hermes-gateway-control.py')
        with self.assertRaises(SystemExit):
            helper.main(['interrupt', '--profile-home', '/x/profiles/voice', '--session', 'house', '--cwd', '/w'])

    def test_gateway_refuses_an_existing_session_it_did_not_create(self):
        import asyncio
        helper = load_tool('voice_gateway_owned', REPO / 'tools/voice-bridge/hermes-gateway-control.py')
        for owned in (None, 'someone-else'):
            client = mock.Mock()
            client.rpc = mock.AsyncMock(side_effect=[{'stored_session_id': 'voice-only', 'execution_generation': 3}])
            with self.assertRaises(helper.NotOwned):
                asyncio.run(helper.control(client, 'ensure', 'house', '/workspace', owned=owned))
            self.assertEqual(client.rpc.call_count, 1, 'nothing after the refused resume')
        client = mock.Mock()
        client.rpc = mock.AsyncMock(side_effect=[{'stored_session_id': 'voice-only', 'execution_generation': 3,
                                                  'execution_state': 'idle'}])
        self.assertEqual(asyncio.run(helper.control(client, 'ensure', 'house', '/workspace', owned='voice-only')),
                         {'status': 'ready', 'session_id': 'voice-only', 'created': False, 'state': 'idle'})
        client.rpc = mock.AsyncMock(side_effect=[{'stored_session_id': 'voice-only'}])
        self.assertIsNone(asyncio.run(helper.control(client, 'ensure', 'house', '/workspace', owned='voice-only'))['state'],
                          'a missing state is not proof of idle')

    def test_slow_upload_cannot_outlast_the_request_deadline(self):
        import socket
        from urllib.parse import urlsplit
        _, cards, url, calls = self.serve(wait_limit_s=0.3)
        u = urlsplit(url)
        body = bytes(wav_bytes(tone(1)))
        sock = socket.create_connection((u.hostname, u.port), timeout=5)
        head = ('POST %s HTTP/1.1\r\nHost: x\r\nContent-Type: audio/wav\r\nContent-Length: %d\r\n'
                'X-Lumen-Request-Id: %s\r\nAuthorization: Bearer tok\r\nX-Lumen-Wait: 1\r\n\r\n'
                % (u.path, len(body), RID)).encode()
        start = time.monotonic()
        sock.sendall(head)
        reply = b''
        try:
            for i in range(0, len(body), 40):           # 40 bytes every 25 ms: each gap far below any socket timeout
                sock.sendall(body[i:i + 40])
                time.sleep(0.025)
                if time.monotonic() - start > 2:
                    break
        except OSError:
            pass                                        # the bridge closed the connection at the deadline
        sock.settimeout(3)
        try:
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                reply += chunk
        except OSError:
            pass
        sock.close()
        self.assertTrue(reply.startswith(b'HTTP/1.1 408') or reply.startswith(b'HTTP/1.0 408'), reply[:80])
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertEqual((calls, cards.shown), ([], []))

    def test_voice_profile_rejects_unbounded_policy(self):
        import yaml
        with tempfile.TemporaryDirectory() as directory:
            args = self.vb.argument_parser().parse_args(['--hermes-home', directory])
            home = Path(directory) / 'profiles' / 'voice'
            home.mkdir(parents=True)
            config = {'model': {'default': 'qwen', 'provider': 'custom', 'base_url': 'http://127.0.0.1:1/v1',
                                'streaming': True},
                      'agent': {'max_turns': 4, 'run_budget_seconds': 80, 'reasoning_effort': 'none'},
                      'mcp_servers': {'mirror': {}},
                      'custom_providers': [{'model': 'qwen', 'base_url': 'http://127.0.0.1:1/v1',
                                            'extra_body': {'max_tokens': 384, 'thinking_budget_tokens': 0,
                                                           'chat_template_kwargs': {'enable_thinking': False}}}]}
            path = home / 'config.yaml'
            path.write_text(yaml.safe_dump(config))
            self.assertEqual(self.vb.validate_voice_policy(args), home)
            for value in (None, 0, 385, True):
                config['custom_providers'][0]['extra_body']['max_tokens'] = value
                path.write_text(yaml.safe_dump(config))
                with self.assertRaises(ValueError):
                    self.vb.validate_voice_policy(args)

    def test_duration_limit(self):
        _, _, url, _ = self.serve()
        self.assertEqual(self.client(url).send(wav_bytes(np.zeros(20 * SAMPLE_RATE, np.int16)), RID, 0.8), 'answered')
        self.assertEqual(self.client(url).send(wav_bytes(np.zeros(21 * SAMPLE_RATE, np.int16)), RID, 0.8), 'refused')

    def test_query_wait_and_token(self):
        import http.client
        from urllib.parse import urlsplit
        _, _, url, _ = self.serve()
        u = urlsplit(url)
        for token, expect in (('tok', 200), ('nope', 401)):
            conn = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
            conn.request('POST', u.path + '?wait=1', body=bytes(wav_bytes(tone(1))),
                         headers={'Content-Type': 'audio/wav', 'X-Lumen-Request-Id': RID, 'Authorization': 'Bearer ' + token})
            resp = conn.getresponse()
            body = json.loads(resp.read())
            conn.close()
            self.assertEqual(resp.status, expect)
            if expect == 200:
                self.assertEqual(body['status'], 'answered')

    def test_answer_card_is_a_valid_agent_card(self):
        contract = load_tool('lumenos_contract', REPO / 'services/lumenos-control/contract.py')
        short = self.vb.Cards.message('Hermes', 'It is three.', 60)
        self.assertEqual((short['title'], short['source'], short['placement'], short['size']), ('Hermes', 'Hermes', 'card', 'glance'))
        self.assertEqual(contract.validate_display(short)['placement'], 'card')
        long = self.vb.Cards.message('Hermes', 'word ' * 100, 60)
        self.assertEqual(long['size'], 'read')
        contract.validate_display(long)

    def test_markdown_answers(self):
        contract = load_tool('lumenos_contract', REPO / 'services/lumenos-control/contract.py')
        table = '| Day | High |\n|:--|--:|\n| Sat | 24 |\n| Sun | 26 |'
        for body in ('- milk\n- eggs', '1. first\n2. second', table, '## Today\nSunny'):
            card = self.vb.Cards.message('Hermes', body, 60)
            self.assertEqual((card['size'], card['content']['format']), ('read', 'markdown'), body)
            contract.validate_display(card)
        self.assertEqual(self.vb.Cards.message('Hermes', 'It is **three**.', 60)['size'], 'glance')
        self.assertEqual(self.vb.unfence('```markdown\n- a\n- b\n```'), '- a\n- b')
        self.assertEqual(self.vb.unfence('Run `ls`.'), 'Run `ls`.')
        self.assertEqual(self.vb.unfence('```\na\n```\ntext\n```\nb\n```'), '```\na\n```\ntext\n```\nb\n```')
        self.assertIn('Markdown', self.vb.PROMPT_BRIDGE)

    def test_markdown_table_becomes_a_table_card(self):
        contract = load_tool('lumenos_contract', REPO / 'services/lumenos-control/contract.py')
        reply = '## Week **ahead**\n\n| Day | Temp | Sky |\n|------|:--:|--:|\n| Sun | **4 C** | Snow |\n| Mon | 2 C |\n\nStay warm.'
        card = self.vb.Cards.table_message('Hermes', reply, 60)
        self.assertEqual((card['type'], card['title'], card['size'], card['placement']), ('table', 'Week ahead', 'read', 'card'))
        self.assertEqual([c['label'] for c in card['content']['columns']], ['Day', 'Temp', 'Sky'])
        self.assertEqual(card['content']['rows'], [['Sun', '4 C', 'Snow'], ['Mon', '2 C', '']])
        contract.validate_display(card)
        bare = self.vb.Cards.table_message('Hermes', 'a | b\n--|--\n1 | 2', 60)
        self.assertEqual((bare['title'], bare['content']['rows']), ('Hermes', [['1', '2']]))
        contract.validate_display(bare)
        for text in ('- milk\n- eggs', 'Use a | b to pipe.', 'One\n---\nTwo', '| only | head |\n|--|--|'):
            self.assertIsNone(self.vb.Cards.table_message('Hermes', text, 60), text)


if __name__ == '__main__':
    unittest.main()
