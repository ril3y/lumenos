"""Indicator feed fields and the renderer ACK on the real kiosk Unix listener (kernel peer
uid), end to end with the wake-word adapter socket and the unmodified wake-word client."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest
from aiohttp import ClientSession, UnixConnector, web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'services/lumenos-control/server'))
import runtime as R  # noqa: E402
sys.path.insert(0, str(ROOT / 'services/lumenos-wakeword'))
from lumenos_wakeword import indicator as client_mod  # noqa: E402


class Auth:
    async def check(self, password=None):
        return 'fake-epoch'


class Kiosk(unittest.IsolatedAsyncioTestCase):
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


if __name__ == '__main__':
    unittest.main()
