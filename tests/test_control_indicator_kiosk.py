"""Indicator feed fields and the renderer ACK on the real kiosk Unix listener (kernel peer
uid), end to end with the wake-word adapter socket and the wake-word daemon's own client
(Lease with its renew/expiry watchdog, VoiceChannel), merged from feat/wakeword-claude.

The lifetime tests (code-lulu HOLD review, contract section 7) drive a real renderer loop over
the kiosk socket and check that the daemon side loses its lease, and its capture is stopped,
within a bounded time after: renderer death, a hidden page, the display going asleep, and a
control restart. The capture child is a stand-in process writing zeros (no microphone)."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from aiohttp import ClientSession, UnixConnector, web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'services/lumenos-control/server'))
import runtime as R  # noqa: E402
sys.path.insert(0, str(ROOT / 'services/lumenos-wakeword'))
from lumenos_wakeword import indicator as client_mod  # noqa: E402
try:
    from lumenos_wakeword.audio import ProcessCapture  # noqa: E402
    from lumenos_wakeword.voice import VoiceChannel  # noqa: E402
    HAVE_NUMPY = True
except ImportError:
    HAVE_NUMPY = False

# Upper bound from the moment visibility is lost to the client's loss callback:
# server detection (<= ACK_FRESH_S for a silent renderer, at once otherwise) + the client's
# renew interval (grant/3) + one renew wait + slack.
LOSS_BOUND_S = R.INDICATOR.ACK_FRESH_S + R.INDICATOR.LEASE_GRANT_S / 3 + R.INDICATOR.RENEW_WAIT_S + 1.0


class Auth:
    async def check(self, password=None):
        return 'fake-epoch'


class KioskBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.control = R.Control(self.root, auth=Auth())
        self.runners = []

    async def asyncTearDown(self):
        for runner in self.runners:
            await runner.cleanup()
        self.control.close()
        self.temp.cleanup()

    async def kiosk(self, uid):
        path = self.root / ('kiosk-%d.sock' % uid)
        runner = web.AppRunner(R.create_kiosk_app(self.control, uid=uid), access_log=None)
        await runner.setup()
        self.runners.append(runner)
        await web.UnixSite(runner, str(path)).start()
        return path


class Kiosk(KioskBase):
    async def test_feed_carries_indicator_and_voice(self):
        path = await self.kiosk(os.getuid())
        async with ClientSession(connector=UnixConnector(path=str(path))) as c:
            async with c.get('http://localhost/display?schema=2') as r:
                value = await r.json()
            self.assertEqual(set(value['indicator']), {'kind', 'seq'})
            self.assertIsNone(value['indicator']['kind'])
            self.assertEqual(set(value['voice']), {'state', 'request_id', 'text', 'level', 'seq'})
            self.assertEqual(value['voice']['state'], 'idle')
            async with c.get('http://localhost/indicator') as r:
                light = await r.json()
            self.assertEqual(light, {'indicator': value['indicator'], 'voice': value['voice']})
            async with c.get('http://localhost/indicator?x=1') as r:
                self.assertEqual(r.status, 400)

    async def test_ack_is_kiosk_only_and_strict(self):
        good = await self.kiosk(os.getuid())
        bad = await self.kiosk(os.getuid() + 1)
        self.control.indicator.awake = lambda: True
        self.control.indicator.leases['x'] = {'kind': 'mic-listening', 'created': 0, 'expires': 1e12, 'hold': 1e12, 'confirmed': True, 'revoked': False}
        feed = self.control.indicator.feed()
        ack = {'indicator_seq': feed['indicator']['seq'], 'voice_seq': feed['voice']['seq'], 'indicator': 'shown', 'voice': 'cleared'}
        async with ClientSession(connector=UnixConnector(path=str(bad))) as c:
            async with c.post('http://localhost/ack', json=ack) as r:
                self.assertEqual(r.status, 403)
            async with c.get('http://localhost/indicator') as r:
                self.assertEqual(r.status, 403)
        self.assertIsNone(self.control.indicator.ack)
        async with ClientSession(connector=UnixConnector(path=str(good))) as c:
            legacy = {'indicator_seq': ack['indicator_seq'], 'voice_seq': ack['voice_seq'], 'visible': True}
            for wrong in (legacy, {**ack, 'indicator': 'visible'}, {**ack, 'voice': True}, {**ack, 'indicator_seq': 1.5},
                          {'indicator': 'shown'}, {**ack, 'extra': 0}):
                async with c.post('http://localhost/ack', json=wrong) as r:
                    self.assertEqual((r.status, (await r.json())['error']), (400, 'ack_invalid'), wrong)
            async with c.post('http://localhost/ack', json=ack) as r:
                self.assertEqual(await r.json(), {'status': 'acknowledged'})
        self.assertTrue(self.control.indicator.indicator_visible())

    async def test_lease_through_adapter_confirmed_by_kiosk_ack(self):
        kiosk = await self.kiosk(os.getuid())
        indicator = R.indicator_for(self.control)
        indicator.ack_wait_s = 1.0
        indicator.awake = lambda: True
        adapter = self.root / 'ind'
        adapter.mkdir(mode=0o750)
        server = await R.INDICATOR.serve(indicator, adapter / 'wakeword.sock', allowed_uid=os.getuid())
        stop = asyncio.Event()

        async def renderer():
            async with ClientSession(connector=UnixConnector(path=str(kiosk))) as c:
                while not stop.is_set():
                    async with c.get('http://localhost/display') as r:
                        value = await r.json()
                    glyph = 'shown' if value['indicator']['kind'] else 'cleared'
                    modal = 'cleared' if value['voice']['state'] in ('idle', 'answered') else 'shown'
                    async with c.post('http://localhost/ack', json={'indicator_seq': value['indicator']['seq'], 'voice_seq': value['voice']['seq'],
                                                                     'indicator': glyph, 'voice': modal}) as r:
                        self.assertEqual(r.status, 200)
                    await asyncio.sleep(0.05)
        task = asyncio.ensure_future(renderer())
        try:
            client = client_mod.IndicatorClient(str(adapter / 'wakeword.sock'), os.getuid())
            lease_id, _ = await asyncio.to_thread(client.lease, 'mic-listening', 30)
            self.assertEqual(self.control.indicator.feed()['indicator']['kind'], 'mic-listening')
            await asyncio.to_thread(client.toast, 'Listening', ttl_s=5)
            entries = self.control.frame(self.control.kiosk_principal)['entries']
            self.assertEqual([(e['publisher'], e['message']['placement'], e['message']['content']['text']) for e in entries], [('wakeword', 'toast', 'Listening')])
            await asyncio.to_thread(client.release, lease_id)
        finally:
            stop.set()
            await task
            server.close()
            await server.wait_closed()


class KioskRenderer:
    """The kiosk renderer over the real kiosk socket: poll /indicator, ACK per surface."""

    def __init__(self, path, every=0.05):
        self.path, self.every = path, every
        self.mode = 'visible'           # visible | hidden | dead
        self.task = None

    async def run(self):
        async with ClientSession(connector=UnixConnector(path=str(self.path))) as c:
            while True:
                if self.mode != 'dead':
                    async with c.get('http://localhost/indicator') as r:
                        value = await r.json()
                    if self.mode == 'hidden':
                        glyph = modal = 'hidden'
                    else:
                        glyph = 'shown' if value['indicator']['kind'] else 'cleared'
                        modal = 'cleared' if value['voice']['state'] in ('idle', 'answered') else 'shown'
                    async with c.post('http://localhost/ack', json={'indicator_seq': value['indicator']['seq'], 'voice_seq': value['voice']['seq'],
                                                                     'indicator': glyph, 'voice': modal}) as r:
                        assert r.status == 200
                await asyncio.sleep(self.every)

    def start(self):
        self.task = asyncio.ensure_future(self.run())
        return self

    async def stop(self):
        self.task.cancel()
        try:
            await self.task
        except asyncio.CancelledError:
            pass


@unittest.skipUnless(HAVE_NUMPY, 'numpy required for the wake-word client modules')
class Lifetime(KioskBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kiosk_path = await self.kiosk(os.getuid())
        self.ind = R.indicator_for(self.control)
        self.awake = True
        self.ind.awake = lambda: self.awake
        self.adapter = self.root / 'ind'
        self.adapter.mkdir(mode=0o750)
        self.sock = self.adapter / 'wakeword.sock'
        self.server = await R.INDICATOR.serve(self.ind, self.sock, allowed_uid=os.getuid())
        self.renderer = KioskRenderer(self.kiosk_path).start()
        self.client = client_mod.IndicatorClient(str(self.sock), os.getuid())

    async def asyncTearDown(self):
        await self.renderer.stop()
        self.server.close()
        await self.server.wait_closed()
        await super().asyncTearDown()

    async def held_lease(self):
        lost = threading.Event()
        lease = client_mod.Lease(self.client, 'mic-listening', ttl_s=30, on_lost=lost.set)
        await asyncio.to_thread(lease.acquire)
        self.addCleanup(lease.release)
        self.assertEqual(lease.granted, R.INDICATOR.LEASE_GRANT_S, 'short grant, not the requested 30 s')
        return lease, lost

    async def wait_lost(self, lost, bound):
        start = time.monotonic()
        while not lost.is_set() and time.monotonic() - start < bound + 2:
            await asyncio.sleep(0.05)
        elapsed = time.monotonic() - start
        self.assertTrue(lost.is_set(), 'lease never lost')
        self.assertLessEqual(elapsed, bound, 'lease outlived its bound')
        return elapsed

    async def test_lease_survives_while_the_renderer_shows_the_glyph(self):
        lease, lost = await self.held_lease()
        await asyncio.sleep(R.INDICATOR.LEASE_GRANT_S + 1.5)          # several renewals
        self.assertTrue(lease.valid())
        self.assertFalse(lost.is_set())

    async def test_renderer_death_stops_the_capture_child(self):
        lease, lost = await self.held_lease()
        # A stand-in capture child (writes zeros, no microphone), stopped by the lease's loss
        # callback exactly as the daemon wires it: SIGTERM, 1 s, SIGKILL, reaped.
        stand_in = [sys.executable, '-c', 'import sys,time\nwhile True:\n sys.stdout.buffer.write(bytes(3840)); sys.stdout.flush(); time.sleep(0.02)']
        cap = {'backend': 'alsa', 'device': 'mic', 'rate': 48000, 'channels': 2, 'format': 'S16_LE', 'channel': 0}
        capture = ProcessCapture(cap, popen=lambda argv, **k: subprocess.Popen(stand_in, **k))
        lease.add_on_lost(lambda: capture.close('protected indicator lost'))
        self.renderer.mode = 'dead'
        await self.wait_lost(lost, LOSS_BOUND_S)
        for _ in range(60):
            if capture.proc.poll() is not None:
                break
            await asyncio.sleep(0.05)
        self.assertIsNotNone(capture.proc.poll(), 'capture child reaped')
        capture.proc.stdout.close()
        self.assertEqual(capture.stop_reason, 'protected indicator lost')
        # The glyph stays in the feed through the stop grace, then goes.
        self.assertEqual(self.ind.feed()['indicator']['kind'], 'mic-listening')

    async def test_hidden_page_loses_the_lease_fast(self):
        lease, lost = await self.held_lease()
        self.renderer.mode = 'hidden'
        await self.wait_lost(lost, R.INDICATOR.LEASE_GRANT_S / 3 + R.INDICATOR.SWEEP_S + 1.0)

    async def test_display_asleep_loses_the_lease_and_refuses_a_new_one(self):
        lease, lost = await self.held_lease()
        self.awake = False
        await self.wait_lost(lost, R.INDICATOR.LEASE_GRANT_S / 3 + R.INDICATOR.SWEEP_S + 1.0)
        with self.assertRaises(client_mod.IndicatorUnavailable) as caught:
            await asyncio.to_thread(client_mod.Lease(self.client, 'mic-listening', ttl_s=30).acquire)
        self.assertIn('indicator_not_visible', str(caught.exception))
        self.awake = True
        again = client_mod.Lease(self.client, 'mic-listening', ttl_s=30)
        await asyncio.to_thread(again.acquire)
        self.addCleanup(again.release)
        self.assertTrue(again.valid(), 're-arms once the display is awake')

    async def test_control_restart_loses_the_lease(self):
        lease, lost = await self.held_lease()
        # A restarted control: a fresh Indicator (new random seqs, no rows) behind the same socket.
        self.server.close()
        await self.server.wait_closed()
        self.control.indicator = None
        fresh = R.indicator_for(self.control)
        fresh.awake = lambda: True
        self.server = await R.INDICATOR.serve(fresh, self.sock, allowed_uid=os.getuid())
        await self.wait_lost(lost, R.INDICATOR.LEASE_GRANT_S / 3 + 1.0)

    async def test_voice_wake_needs_the_modal_on_glass_and_old_requests_are_dropped(self):
        lease, lost = await self.held_lease()
        sounds = []
        channel = VoiceChannel(self.client, sound=lambda: sounds.append(1), threaded=False)
        a = await asyncio.to_thread(channel.begin, 'a' * 16, None, 30)
        self.assertIs(a.visible, True)
        self.assertEqual(sounds, [1])
        b = await asyncio.to_thread(channel.begin, 'b' * 16, None, 30)
        self.assertEqual(sounds, [1, 1])
        await asyncio.to_thread(channel.state, a, 'answered')
        voice = self.ind.feed()['voice']
        self.assertEqual((voice['state'], voice['request_id']), ('listening', 'b' * 16), "A's late answer never replaced B")
        # Even a raw late answer for A is refused by control.
        with self.assertRaises(client_mod.IndicatorUnavailable) as caught:
            await asyncio.to_thread(self.client.voice, 'answered', 'a' * 16, ttl_s=5)
        self.assertIn('stale_request', str(caught.exception))
        # Display asleep: no wake is confirmed and no sound plays.
        self.awake = False
        c = await asyncio.to_thread(channel.begin, 'c' * 16, None, 30)
        self.assertIs(c.visible, False)
        self.assertEqual(sounds, [1, 1], 'no sound for a wake refused while asleep')
        self.assertIsNot(b, c)


if __name__ == '__main__':
    unittest.main()
