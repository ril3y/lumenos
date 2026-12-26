"""Setup guidance: durable owner choice, exact origin, no agent authority or network fetch."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from aiohttp import ClientSession, UnixConnector, web
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'services/lumenos-control/server'))
import runtime as R

ORIGIN = 'https://192.168.1.196:8443'


class Auth:
    async def check(self, password=None):
        return 'synthetic-epoch' if password in (None, 'synthetic-password') else None


class Setup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.control = R.Control(self.root, auth=Auth(), utc=lambda: 2000000000.)
        self.client = TestClient(TestServer(R.create_app(self.control, origin=ORIGIN, networks=['127.0.0.0/8'])))
        await self.client.start_server()
        self.control.setup_card.configure(ORIGIN, '192.168.1.196', 'a' * 64)
        self.control.setup_card.listening = True
        self.control.setup_card.addresses = lambda: {'192.168.1.196'}
        self.headers = {'Host': '192.168.1.196:8443', 'Origin': ORIGIN}

    async def asyncTearDown(self):
        await self.client.close()
        self.control.close()
        self.temp.cleanup()

    async def request(self, method, path, data=None, headers=None):
        response = await self.client.request(method, path, json=data, headers=headers or self.headers)
        return response, await response.json()

    async def login(self):
        response, value = await self.request('POST', '/owner/login', {'password': 'synthetic-password'})
        self.assertEqual(response.status, 200, value)
        return dict(self.headers, Cookie=response.headers['Set-Cookie'].split(';')[0], **{'X-CSRF-Token': value['csrf']})

    async def test_first_login_only_hides_and_preference_survives_login_and_restart(self):
        self.assertTrue(self.control.setup_card.snapshot()['show_setup'])
        response, _ = await self.request('POST', '/owner/login', {'password': 'wrong'})
        self.assertEqual(response.status, 401)
        self.assertFalse(self.control.setup_card.snapshot()['owner_signed_in'])
        owner = await self.login()
        response, value = await self.request('GET', '/owner/setup', headers=owner)
        self.assertEqual(response.status, 200)
        self.assertTrue(value['owner_signed_in'])
        self.assertFalse(value['show_setup'])
        response, value = await self.request('PUT', '/owner/setup', {'revision': value['revision'], 'show_setup': True}, owner)
        self.assertEqual(response.status, 200, value)
        await self.login()
        self.assertTrue(self.control.setup_card.snapshot()['show_setup'])
        self.control.close()
        self.control = R.Control(self.root, auth=Auth(), utc=lambda: 2000000000.)
        self.assertTrue(self.control.setup_card.snapshot()['owner_signed_in'])
        self.assertTrue(self.control.setup_card.snapshot()['show_setup'])

    async def test_migrates_existing_login_audit_but_not_agent_activity(self):
        self.control.close()
        import sqlite3
        database = sqlite3.connect(self.root / 'control.sqlite')
        database.execute('DROP TABLE setup_card')
        database.execute("INSERT INTO audit(ts,event,subject) VALUES(1,'owner.login','')")
        database.commit(); database.close()
        self.control = R.Control(self.root, auth=Auth(), utc=lambda: 2000000000.)
        value = self.control.setup_card.snapshot()
        self.assertTrue(value['owner_signed_in'])
        self.assertFalse(value['show_setup'])

    async def test_agent_activity_does_not_hide_setup_or_count_as_owner(self):
        with self.control.tokens.db:
            self.control.tokens.audit(self.control.utc(), 'display.show', 'synthetic-agent')
        self.assertFalse(self.control.setup_card.snapshot()['owner_signed_in'])
        self.assertTrue(self.control.setup_card.snapshot()['show_setup'])
        self.control.close()
        self.control = R.Control(self.root, auth=Auth(), utc=lambda: 2000000000.)
        self.assertTrue(self.control.setup_card.snapshot()['show_setup'])

    async def test_owner_only_same_origin_csrf_and_independent_cas(self):
        response, _ = await self.request('GET', '/owner/setup')
        self.assertEqual(response.status, 401)
        key = self.control.tokens.create('synthetic', ['state:read'], None, self.control.utc())
        response, _ = await self.request('PUT', '/owner/setup', {'revision': 0, 'show_setup': True}, dict(self.headers, Authorization='Bearer ' + key['key']))
        self.assertEqual(response.status, 401)
        owner = await self.login()
        for bad in (dict(owner, Origin='https://evil.test'), {k: v for k, v in owner.items() if k != 'X-CSRF-Token'}):
            response, _ = await self.request('PUT', '/owner/setup', {'revision': 1, 'show_setup': True}, bad)
            self.assertEqual(response.status, 403)
        response, _ = await self.request('GET', '/owner/setup', headers={k: v for k, v in owner.items() if k != 'Origin'})
        self.assertEqual(response.status, 403)
        for invalid in ({'revision': True, 'show_setup': True}, {'revision': 10**100, 'show_setup': True}, {'revision': 1, 'show_setup': 1}, {'revision': 1, 'show_setup': True, 'base_url': 'https://evil.test'}):
            response, _ = await self.request('PUT', '/owner/setup', invalid, owner)
            self.assertEqual(response.status, 400)
        response, _ = await self.request('PUT', '/owner/setup', {'revision': 0, 'show_setup': True}, owner)
        self.assertEqual(response.status, 409)
        self.assertEqual(self.control.read_settings(self.control.owner_principal)[0], 0)

    async def test_audit_failure_rolls_back_login_and_choice(self):
        def fail(*_):
            raise OSError('synthetic full disk')
        audit = self.control.tokens.audit
        self.control.tokens.audit = fail
        response, _ = await self.request('POST', '/owner/login', {'password': 'synthetic-password'})
        self.assertEqual(response.status, 503)
        self.assertFalse(self.control.setup_card.snapshot()['owner_signed_in'])
        self.assertFalse(self.control.sessions)
        self.control.tokens.audit = audit
        owner = await self.login()
        self.control.tokens.audit = fail
        response, _ = await self.request('PUT', '/owner/setup', {'revision': 1, 'show_setup': True}, owner)
        self.assertEqual(response.status, 503)
        self.assertFalse(self.control.setup_card.snapshot()['show_setup'])

    async def test_address_loss_and_no_listener_fail_closed_without_changing_preference(self):
        value = self.control.setup_card.snapshot()
        self.assertEqual(value['base_url'], ORIGIN)
        self.assertEqual(value['certificate_sha256'], 'a' * 64)
        self.assertEqual(value['status'], 'ready')
        self.control.setup_card.addresses = lambda: {'192.168.1.197'}
        value = self.control.setup_card.snapshot()
        self.assertEqual(value['status'], 'address_changed')
        self.assertIsNone(value['base_url'])
        self.assertIsNone(value['certificate_sha256'])
        self.assertTrue(value['show_setup'])
        self.control.setup_card.addresses = lambda: None
        self.assertEqual(self.control.setup_card.snapshot()['status'], 'unavailable')
        self.control.setup_card.addresses = lambda: {'192.168.1.196'}
        self.control.setup_card.listening = False
        self.assertIsNone(self.control.setup_card.snapshot()['base_url'])

    async def test_unix_feed_only_and_no_agent_queue_changes(self):
        runner = web.AppRunner(R.create_kiosk_app(self.control, uid=os.getuid()))
        await runner.setup()
        path = self.root / 'kiosk.sock'
        try:
            await web.UnixSite(runner, str(path)).start()
            async with ClientSession(connector=UnixConnector(path=str(path))) as client:
                async with client.get('http://localhost/display') as response:
                    value = await response.json()
                    self.assertEqual(value['setup']['base_url'], ORIGIN)
                    self.assertEqual(value['display']['entries'], [])
            response, _ = await self.request('GET', '/display')
            self.assertEqual(response.status, 404)
        finally:
            await runner.cleanup()


class AddressRead(unittest.TestCase):
    def test_actual_local_read_and_no_network_or_netlink_socket(self):
        real_socket = R.SETUP.socket.socket
        def socket_only_inet(family, kind):
            self.assertEqual((family, kind), (R.SETUP.socket.AF_INET, R.SETUP.socket.SOCK_DGRAM))
            return real_socket(family, kind)
        with mock.patch.object(R.SETUP.socket, 'socket', side_effect=socket_only_inet):
            assigned = R.SETUP.local_addresses()
        self.assertIsNotNone(assigned)
        self.assertIn('127.0.0.1', assigned)

    def test_address_read_refusal_and_malformed_kernel_table_fail_closed(self):
        with mock.patch.object(R.SETUP.os, 'listdir', side_effect=PermissionError):
            self.assertIsNone(R.SETUP.local_addresses())
        with mock.patch('builtins.open', mock.mock_open(read_data=b'not-a-kernel-address\n')):
            self.assertIsNone(R.SETUP.local_addresses())

    def test_announcement_refuses_unmatched_origin_and_invalid_fingerprint(self):
        with tempfile.TemporaryDirectory() as folder:
            control = R.Control(Path(folder), auth=Auth(), utc=lambda: 2000000000.)
            try:
                for origin, bind, fingerprint in (
                        (ORIGIN, '192.168.1.197', 'a' * 64),
                        ('https://mirror.test:8443', '192.168.1.196', 'a' * 64),
                        (ORIGIN + '/untrusted', '192.168.1.196', 'a' * 64),
                        (ORIGIN, '192.168.1.196', '<untrusted>')):
                    control.setup_card.configure(origin, bind, fingerprint)
                    control.setup_card.listening = True
                    self.assertIsNone(control.setup_card.snapshot()['base_url'])
            finally:
                control.close()


if __name__ == '__main__':
    unittest.main()
