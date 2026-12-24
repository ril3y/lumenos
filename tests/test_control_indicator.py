"""Wake-word indicator adapter: strict lines, peer credentials, renderer-ACKed leases and voice
states, dead-man expiry, coalescing and rate limits. Real AF_UNIX sockets in a temp dir; the
wake-word client from services/lumenos-wakeword talks to it unmodified."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
spec = importlib.util.spec_from_file_location('indicator_under_test', BASE / 'indicator.py')
I = importlib.util.module_from_spec(spec)
spec.loader.exec_module(I)
sys.path.insert(0, str(ROOT / 'services/lumenos-wakeword'))
from lumenos_wakeword import indicator as client_mod  # noqa: E402


class Clock:
    def __init__(self):
        self.offset = 0.0

    def __call__(self):
        return time.monotonic() + self.offset


def line(**value):
    return (json.dumps({'schema': 1, **value}) + '\n').encode()


class Renderer:
    """Polls the feed like the kiosk renderer and ACKs what it 'drew'."""

    def __init__(self, indicator, visible=True, every=0.02):
        self.indicator, self.visible, self.every, self.task = indicator, visible, every, None

    async def run(self):
        while True:
            feed = self.indicator.feed()
            self.indicator.acknowledge(feed['indicator']['seq'], feed['voice']['seq'], self.visible)
            await asyncio.sleep(self.every)

    def __enter__(self):
        self.task = asyncio.ensure_future(self.run())
        return self

    def __exit__(self, *exc):
        self.task.cancel()


class Parsing(unittest.TestCase):
    def test_strict_lines(self):
        ok = I.parse_line(line(op='release', lease_id='abc'))
        self.assertEqual(ok['op'], 'release')
        bad = [b'', b'{}', b'{"schema":1,"op":"release","lease_id":"a"}',                  # no newline
               b'{"schema":1,"op":"release","lease_id":"a"}\n\n',
               b'{"schema":1,"schema":1,"op":"release","lease_id":"a"}\n',               # duplicate key
               b'{"schema":true,"op":"release","lease_id":"a"}\n',
               b'{"schema":2,"op":"release","lease_id":"a"}\n',
               b'{"schema":1,"op":"release","lease_id":"a","extra":1}\n',
               b'{"schema":1,"op":"shell"}\n', b'[1]\n', b'\xff\n',
               b'{"schema":1,"op":"voice","state":"wake","request_id":"0123456789abcdef","ttl_s":NaN}\n',
               line(op='toast', slot='status', text='x' * 5000, level='info', ttl_s=5)]
        for raw in bad:
            with self.assertRaises(I.IndicatorError, msg=raw[:60]):
                I.parse_line(raw)

    def test_display_asleep_is_fail_awake(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            self.assertFalse(I.display_asleep(path))
            path.write_text(json.dumps({'awake': False, 'ts': time.time()}))
            os.chmod(path, 0o644)
            self.assertTrue(I.display_asleep(path))
            self.assertFalse(I.display_asleep(path, owners={os.getuid() + 1}))
            path.write_text(json.dumps({'awake': False, 'ts': time.time() - 60}))
            self.assertFalse(I.display_asleep(path), 'stale state counts as awake')
            path.write_text(json.dumps({'awake': True, 'ts': time.time()}))
            self.assertFalse(I.display_asleep(path))
            os.chmod(path, 0o666)
            self.assertFalse(I.display_asleep(path))


class Semantics(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = Clock()
        self.toasts = []
        self.ind = I.Indicator(clock=self.clock, utc=lambda: 2000000000.0, toast=lambda *a: self.toasts.append(a))
        self.ind.ack_wait_s = 0.3

    async def call(self, **value):
        return json.loads(await I.answer(self.ind, line(**value)))

    async def test_lease_requires_fresh_ack_of_current_seq(self):
        self.assertEqual(await self.call(op='lease', kind='mic-listening', ttl_s=30), {'ok': False, 'error': 'indicator_not_visible'})
        self.assertIsNone(self.ind.kind, 'a refused lease does not keep the glyph')
        # An ACK of an old sequence (or visible=false) never confirms.
        self.ind.acknowledge(self.ind.indicator_seq, self.ind.voice_seq, True)
        self.assertEqual((await self.call(op='lease', kind='mic-listening', ttl_s=30))['error'], 'indicator_not_visible')
        with Renderer(self.ind, visible=False):
            self.assertEqual((await self.call(op='lease', kind='mic-listening', ttl_s=30))['error'], 'indicator_not_visible')
        with Renderer(self.ind):
            granted = await self.call(op='lease', kind='mic-listening', ttl_s=30)
            self.assertEqual(set(granted), {'ok', 'lease_id', 'ttl_s'})
            self.assertEqual(self.ind.feed()['indicator']['kind'], 'mic-listening')
            renewed = await self.call(op='renew', lease_id=granted['lease_id'], ttl_s=30)
            self.assertEqual(renewed, {'ok': True, 'lease_id': granted['lease_id'], 'ttl_s': 30})
        # Renderer gone: the ACK goes stale after 2 s and renew refuses (and drops the glyph).
        self.clock.offset += I.ACK_FRESH_S + 0.1
        self.assertEqual((await self.call(op='renew', lease_id=granted['lease_id'], ttl_s=30))['error'], 'indicator_not_visible')
        self.assertIsNone(self.ind.kind)
        self.assertEqual((await self.call(op='renew', lease_id=granted['lease_id'], ttl_s=30))['error'], 'lease_expired')
        self.assertEqual((await self.call(op='renew', lease_id='never', ttl_s=30))['error'], 'lease_unknown')

    async def test_kinds_are_distinct_and_recording_wins(self):
        with Renderer(self.ind):
            listening = await self.call(op='lease', kind='mic-listening', ttl_s=30)
            seq = self.ind.indicator_seq
            recording = await self.call(op='lease', kind='mic-recording', ttl_s=30)
            self.assertEqual(self.ind.feed()['indicator'], {'kind': 'mic-recording', 'seq': seq + 1})
            self.assertEqual(await self.call(op='release', lease_id=recording['lease_id']), {'ok': True})
            self.assertEqual(self.ind.feed()['indicator']['kind'], 'mic-listening')
            self.assertEqual(await self.call(op='release', lease_id=recording['lease_id']), {'ok': True}, 'idempotent')
            await self.call(op='release', lease_id=listening['lease_id'])
        self.assertEqual(self.ind.feed()['indicator']['kind'], None)

    async def test_dead_man_expiry_clears_glyph(self):
        with Renderer(self.ind):
            granted = await self.call(op='lease', kind='mic-recording', ttl_s=5)
        self.clock.offset += 5.01
        self.assertIsNone(self.ind.feed()['indicator']['kind'])
        self.assertEqual((await self.call(op='renew', lease_id=granted['lease_id'], ttl_s=5))['error'], 'lease_expired')

    async def test_recording_refused_while_asleep_listening_kept(self):
        self.ind.asleep = lambda: True
        with Renderer(self.ind):
            self.assertEqual((await self.call(op='lease', kind='mic-recording', ttl_s=30))['error'], 'indicator_not_visible')
            self.assertTrue((await self.call(op='lease', kind='mic-listening', ttl_s=30))['ok'])
            self.assertEqual(await self.call(op='voice', state='wake', request_id='0123456789abcdef', ttl_s=10), {'ok': True, 'visible': False})

    async def test_voice_waits_for_ack_of_that_seq(self):
        rid = '0123456789abcdef'
        self.assertEqual(await self.call(op='voice', state='wake', request_id=rid, ttl_s=10), {'ok': True, 'visible': False})
        with Renderer(self.ind):
            self.assertEqual(await self.call(op='voice', state='listening', request_id=rid, ttl_s=10, level=0.4), {'ok': True, 'visible': True})
            self.assertEqual(self.ind.feed()['voice']['state'], 'listening')
            self.assertEqual(await self.call(op='voice', state='thinking', request_id=rid, ttl_s=60, text='turn on the lights'), {'ok': True, 'visible': True})
            feed = self.ind.feed()['voice']
            self.assertEqual((feed['state'], feed['text'], feed['request_id']), ('thinking', 'turn on the lights', rid))
            self.assertEqual(await self.call(op='voice', state='answered', request_id=rid, ttl_s=4), {'ok': True, 'visible': True})
        status = self.ind.status()
        self.assertEqual((status['last_result'], status['last_wake_utc']), ('answered', 2000000000))
        self.assertNotIn('turn on', json.dumps(status), 'no transcript in owner status')
        self.clock.offset += 4.01
        self.assertEqual(self.ind.feed()['voice']['state'], 'idle', 'ttl dead-man clears the modal')

    async def test_voice_level_coalesced_and_idle(self):
        rid = 'fedcba9876543210'
        with Renderer(self.ind):
            await self.call(op='voice', state='listening', request_id=rid, ttl_s=10, level=0.1)
            seq = self.ind.voice_seq
            for i in range(5):
                reply = await self.call(op='voice', state='listening', request_id=rid, ttl_s=10, level=0.2 + i / 10)
                self.assertTrue(reply['ok'])
            self.assertEqual(self.ind.voice_seq, seq, 'level updates do not need a new ACK')
            self.assertEqual(self.ind.feed()['voice']['level'], 0.1, 'within 100 ms the feed keeps the applied level')
            await asyncio.sleep(0.11)
            self.assertAlmostEqual(self.ind.feed()['voice']['level'], 0.6)
            self.assertEqual(await self.call(op='voice', state='idle', request_id=rid, ttl_s=1), {'ok': True, 'visible': True})
            self.assertEqual(self.ind.feed()['voice'], {'state': 'idle', 'request_id': None, 'text': None, 'level': None, 'seq': seq + 1})
        for bad in ({'state': 'thinking', 'level': 0.5}, {'state': 'listening', 'level': 1.5}, {'state': 'listening', 'level': True},
                    {'state': 'wake', 'text': 'a\nb'}, {'state': 'wake', 'text': 'x' * 201}, {'state': 'wake', 'ttl_s': 91},
                    {'state': 'wake', 'request_id': 'ABCDEF0123456789'}, {'state': 'shout'}):
            value = {'op': 'voice', 'state': 'wake', 'request_id': rid, 'ttl_s': 5, **bad}
            self.assertEqual(await self.call(**value), {'ok': False, 'error': 'invalid'}, bad)

    async def test_rate_limits(self):
        codes = [(await self.call(op='release', lease_id='x'))['ok'] for _ in range(60)]
        self.assertIn(False, codes)
        self.assertEqual((await self.call(op='release', lease_id='x')).get('error'), 'rate_limited')
        self.ind.buckets.clear()
        replies = [await self.call(op='toast', slot='status', text='Listening', level='info', ttl_s=5) for _ in range(8)]
        self.assertEqual(sum(r['ok'] for r in replies), 6)
        self.assertEqual(replies[-1]['error'], 'rate_limited')
        self.assertEqual(self.toasts[0], ('status', 'Listening', 'info', 5))


class Socket(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.chmod(self.tmp.name, 0o750)
        self.path = Path(self.tmp.name) / 'wakeword.sock'
        self.ind = I.Indicator()
        self.ind.ack_wait_s = 0.3

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_peer_credentials_and_unmodified_client(self):
        server = await I.serve(self.ind, self.path, allowed_uid=os.getuid())
        try:
            self.assertEqual(oct(os.stat(self.path).st_mode & 0o777), '0o660')
            client = client_mod.IndicatorClient(str(self.path), os.getuid())
            with Renderer(self.ind):
                lease_id, ttl = await asyncio.to_thread(client.lease, 'mic-listening', 30)
                self.assertEqual(ttl, 30)
                self.assertEqual(await asyncio.to_thread(client.renew, lease_id, 30), 30)
                await asyncio.to_thread(client.release, lease_id)
            with self.assertRaises(client_mod.IndicatorUnavailable):
                await asyncio.to_thread(client.lease, 'mic-listening', 30)
        finally:
            server.close()
            await server.wait_closed()
        server = await I.serve(self.ind, self.path, allowed_uid=os.getuid() + 1)
        try:
            def refused():
                with socket.socket(socket.AF_UNIX) as conn:
                    conn.settimeout(2)
                    conn.connect(str(self.path))
                    try:
                        conn.sendall(line(op='release', lease_id='a'))
                        return conn.recv(100)
                    except ConnectionResetError:
                        return b''
            self.assertEqual(await asyncio.to_thread(refused), b'', 'another uid gets no reply at all')
        finally:
            server.close()
            await server.wait_closed()

    async def test_oversized_and_trailing_lines_refused(self):
        server = await I.serve(self.ind, self.path, allowed_uid=os.getuid())
        try:
            def send(raw):
                with socket.socket(socket.AF_UNIX) as conn:
                    conn.settimeout(3)
                    conn.connect(str(self.path))
                    conn.sendall(raw)
                    data = b''
                    while not data.endswith(b'\n'):
                        chunk = conn.recv(4097)
                        if not chunk:
                            break
                        data += chunk
                    return data
            self.assertEqual(json.loads(await asyncio.to_thread(send, b'x' * 5000 + b'\n')), {'ok': False, 'error': 'invalid'})
            self.assertEqual(json.loads(await asyncio.to_thread(send, b'{"schema":1,"op":"release","lease_id":"a"}')), {'ok': False, 'error': 'invalid'})
        finally:
            server.close()
            await server.wait_closed()

    async def test_bind_refuses_untrusted_directory_and_foreign_files(self):
        self.path.write_text('not a socket')
        with self.assertRaises(I.IndicatorError):
            I.bind_socket(self.path)
        self.path.unlink()
        os.chmod(self.tmp.name, 0o777)
        with self.assertRaises(I.IndicatorError):
            I.bind_socket(self.path)


if __name__ == '__main__':
    unittest.main()
