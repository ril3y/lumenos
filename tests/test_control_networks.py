"""Exercise network edits through real owner sessions, without touching the machine's config."""
import asyncio
import importlib.util
import ipaddress
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

BASE = Path(__file__).resolve().parents[1] / 'services/lumenos-control/server'


def load(name):
    spec = importlib.util.spec_from_file_location(name, BASE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


R = load('runtime')
N = load('networks_routes')
PATH = '/owner/networks'


class Auth:
    async def check(self, password=None):
        return 'epoch' if password in (None, 'right') else None


class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.control = R.Control(Path(tmp.name), auth=Auth(), utc=lambda: 2000000000.)
        self.addCleanup(self.control.close)
        self.nets = ['127.0.0.0/8', '192.168.3.0/24']
        self.sent = []
        origin = 'https://mirror.test:8443'
        self.headers = {'Host': 'mirror.test:8443', 'Origin': origin}
        app = R.create_app(self.control, origin=origin, networks=self.nets,
                           network_reader=self.reader, network_send=self.edit, network_bind='192.168.3.8')
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    def reader(self):
        return json.dumps(self.nets).encode(), R.CONFIG.networks(self.nets)

    async def edit(self, value):
        self.sent.append(value)
        self.nets = N.policy.plan(self.nets, value['op'], value['network'], value['peer'])

    async def login(self):
        r = await self.client.post('/owner/login', headers=self.headers, json={'password': 'right'})
        self.headers.update({'Cookie': r.headers['Set-Cookie'].split(';')[0], 'X-CSRF-Token': (await r.json())['csrf']})
        page = await self.client.get(PATH, headers=self.headers)
        self.assertEqual(page.status, 200)
        value = await page.json()
        self.assertEqual(value['protected'], ['127.0.0.0/8'])
        return dict(op='add', revision=value['revision'], network='10.0.0.5', password='right')

    async def post(self, data, status):
        r = await self.client.post(PATH, headers=self.headers, json=data)
        reply = await r.json()
        self.assertEqual(r.status, status, reply)
        return reply

    async def test_round_trip(self):
        data = await self.login()
        reply = await self.post(data, 200)
        self.assertEqual(reply['networks'][-1], '10.0.0.5/32')
        self.assertEqual(self.sent, [dict(op='add', network='10.0.0.5', revision=data['revision'], peer='127.0.0.1')])
        self.assertEqual((await self.post(data, 409))['error'], 'networks_stale')
        reply = await self.post(dict(data, op='remove', revision=reply['revision']), 200)
        self.assertEqual(reply['networks'], ['127.0.0.0/8', '192.168.3.0/24'])
        self.assertEqual(len(self.sent), 2)

    async def test_auth_and_current_peer(self):
        self.assertEqual((await self.client.get(PATH, headers=self.headers)).status, 401)
        data = await self.login()
        await self.post(dict(data, peer='192.168.3.2'), 400)
        await self.post(dict(data, network='0.0.0.0/0'), 400)
        reply = await self.post(dict(data, op='remove', network='127.0.0.0/8'), 409)
        self.assertEqual(reply['error'], 'networks_current')
        await self.post(dict(data, password='wrong'), 401)
        self.headers['X-CSRF-Token'] = 'wrong'
        await self.post(data, 403)
        self.headers['X-Forwarded-For'] = '192.168.3.2'
        await self.post(data, 403)
        self.assertFalse(self.sent)

    async def test_logout_during_password(self):
        data = await self.login()
        async def logout(*args, **kwargs):
            self.control.sessions.clear()
            return 'epoch'
        self.control.password = logout
        await self.post(data, 401)
        self.assertFalse(self.sent)

    async def test_readback_is_mandatory(self):
        data = await self.login()
        with mock.patch.object(N.policy, 'plan', return_value=list(self.nets)):
            await self.post(data, 409)

    async def test_live_boundary_rechecks_every_request(self):
        await self.login()
        self.nets = ['192.168.3.0/24']
        self.assertEqual((await self.client.get('/owner/state', headers=self.headers)).status, 403)

    async def test_disconnect_only_removed_peers(self):
        access = N.Access([], self.reader)
        keep, drop = mock.Mock(), mock.Mock()
        access.active = {keep: ipaddress.ip_address('127.0.0.1'), drop: ipaddress.ip_address('192.168.3.2')}
        self.nets.pop()
        access.sweep()
        drop.abort.assert_called_once()
        keep.abort.assert_not_called()
        self.nets.clear()
        access.sweep()
        keep.abort.assert_not_called()
        self.assertEqual(access.admission(), (ipaddress.ip_network('127.0.0.0/8'),))

    async def test_running_stream_closes_on_network_removal(self):
        from aiohttp import web, ClientConnectionError
        done = asyncio.Event()
        async def stream(request):
            response = web.StreamResponse()
            await response.prepare(request)
            await response.write(b'first')
            await done.wait()
            return response

        app = R.create_app(self.control, origin=self.headers['Origin'], networks=self.nets,
                           network_reader=self.reader, network_send=self.edit, network_bind='192.168.3.8')
        app.router.add_get('/test-stream', stream)
        async with TestClient(TestServer(app)) as client:
            try:
                response = await client.get('/test-stream', headers=self.headers)
                self.assertEqual(await response.content.readexactly(5), b'first')
                self.nets = ['192.168.3.0/24']
                from aiohttp import ClientPayloadError
                with self.assertRaises((ClientConnectionError, ClientPayloadError)):
                    await asyncio.wait_for(response.read(), 2)
            finally:
                done.set()

    async def test_vpn_cannot_remove_bind_range(self):
        data = await self.login()
        view = await (await self.client.get(PATH, headers=self.headers)).json()
        self.assertEqual(view['home'], ['192.168.3.0/24'])
        reply = await self.post(dict(data, op='remove', network='192.168.3.0/24'), 409)
        self.assertEqual(reply['error'], 'networks_home')
        self.assertFalse(self.sent)

    async def test_bad_read_preserves_admission_but_blocks_edits(self):
        data = await self.login()
        self.nets = []
        self.assertEqual((await self.client.get('/owner/state', headers=self.headers)).status, 200)
        self.assertEqual((await self.client.get(PATH, headers=self.headers)).status, 503)
        self.assertEqual((await self.post(data, 503))['error'], 'networks_unavailable')
        self.assertFalse(self.sent)

    async def test_unreadable_after_save_returns_error_without_disconnect(self):
        data = await self.login()
        with mock.patch.object(N.policy, 'plan', return_value=[]):
            self.assertEqual((await self.post(data, 503))['error'], 'networks_unavailable')
        self.assertEqual(len(self.sent), 1)
        self.assertEqual((await self.client.get('/owner/state', headers=self.headers)).status, 200)

    async def test_get_requires_same_origin(self):
        await self.login()
        headers = dict(self.headers, Origin='https://elsewhere.test')
        self.assertEqual((await self.client.get(PATH, headers=headers)).status, 403)

    async def test_rate_gate_and_audit_before_dispatch(self):
        data = await self.login()
        with mock.patch.object(self.control, 'rate', side_effect=R.Refused(429, 'limited')) as rate:
            await self.post(data, 429)
            rate.assert_called_once_with('network-changes', 12, 60)
        with mock.patch.object(self.control.tokens, 'audit', side_effect=OSError):
            await self.post(data, 503)
        self.assertFalse(self.sent)

    async def test_helper_peer_is_root_before_send(self):
        import struct
        reader = mock.AsyncMock()
        reader.readuntil.return_value = b'{"ok":true}\n'
        writer = mock.Mock()
        writer.drain = mock.AsyncMock()
        writer.get_extra_info.return_value.getsockopt.return_value = struct.pack('3i', 1, 1234, 1234)
        with mock.patch.object(asyncio, 'open_unix_connection', return_value=(reader, writer)):
            with self.assertRaisesRegex(OSError, 'helper identity'):
                await N.dispatch({})
        writer.write.assert_not_called()
        writer.close.assert_called_once()
        writer.get_extra_info.return_value.getsockopt.return_value = struct.pack('3i', 1, 0, 0)
        with mock.patch.object(asyncio, 'open_unix_connection', return_value=(reader, writer)):
            await N.dispatch({})
        writer.write.assert_called_once_with(b'{}\n')

    async def test_live_reader_rejects_other_field_drift(self):
        cfg = dict(bind='192.168.1.2', origin='https://192.168.1.2:8443', port=8443,
                   state='/state', cert='/cert', key='/key', auth_socket='/auth',
                   kiosk_socket='/kiosk', networks=['192.168.1.0/24'])
        raw = json.dumps(dict(cfg, networks=self.nets)).encode()
        with mock.patch.object(R, 'trusted_file', return_value=raw) as reader:
            self.assertEqual(R.read_networks('/cfg', cfg), (raw, R.CONFIG.networks(self.nets)))
            reader.assert_called_once_with('/cfg', root_only=True)
            reader.return_value = json.dumps(dict(cfg, cert='/another')).encode()
            with self.assertRaises(R.Refused):
                R.read_networks('/cfg', cfg)
