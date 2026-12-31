"""Owner camera "Look in" live view (control side): the camera is never viewed without the sign
proven on the Mirror's screen. A fake renderer ACKs cards the way the kiosk page does, a fake
helper speaks the camera helper's socket protocol on a real AF_UNIX socket, and the wake feed is
written under a temp root. No device, no network beyond loopback, no systemd."""
import asyncio
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

from aiohttp import ClientSession, DummyCookieJar, UnixConnector, web
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
sys.path.insert(0, str(BASE))
import runtime as R  # noqa: E402


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


OK = b'{"ok":true}\n'
JPEG = b'\xff\xd8' + bytes(range(256)) * 4 + b'\xff\xd9'
BOOT = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
FAST = {'CUSTODY_POLL_S': 0.05, 'FEED_PERIOD_S': 0.05, 'PRIVACY_POLL_S': 0.05}


def part(data=JPEG, kind=b'image/jpeg', length=None, boundary=b'lumenosview'):
    return b'--%s\r\nContent-type: %s\r\nContent-length: %d\r\n\r\n' % (boundary, kind, len(data) if length is None else length) + data + b'\r\n'


class Auth:
    async def check(self, password=None):
        return 'epoch' if password in (None, 'right') else None


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        top = Path(self.tmp.name)
        self.root = top / 'root'            # the feed's trust root: only the wake feed may appear under it
        self.run = self.root / 'run/lumenos-control'
        self.run.mkdir(parents=True)
        for folder in (self.root, self.root / 'run', self.run):
            os.chmod(folder, 0o755)
        self.feed = self.run / 'camera-view.json'
        (top / 'state').mkdir(mode=0o700)
        self.sock = top / 'helper.sock'
        self.allowed, self.awake, self.renderer_paints = True, True, True
        self.line, self.script, self.interval, self.frame = OK, None, 0.02, JPEG
        self.connects, self.hangups, self.seen_feed = [], 0, []
        self.helper = await asyncio.start_unix_server(self.serve, str(self.sock))
        self.control = R.Control(top / 'state', auth=Auth(), utc=lambda: 2000000000.)
        self.origin = 'https://mirror.test:8443'
        self.headers = {'Host': 'mirror.test:8443', 'Origin': self.origin}

        async def connect():
            return await self.C.connect_helper(str(self.sock), peer_uid=os.getuid())

        async def privacy():
            return self.allowed
        app = R.create_app(self.control, origin=self.origin, networks=['127.0.0.0/8'],
                           camera_view={'connect': connect, 'privacy': privacy, 'feed_path': self.feed, 'trust_root': self.root})
        self.C = sys.modules['lumenos_camera_view']
        self.tune(**FAST)
        self.indicator = R.indicator_for(self.control)
        self.indicator.awake = lambda: self.awake
        self.client = TestClient(TestServer(app), cookie_jar=DummyCookieJar())
        await self.client.start_server()
        self.renderer = asyncio.create_task(self.paint())

    async def asyncTearDown(self):
        self.renderer.cancel()
        await self.client.close()
        self.helper.close()
        self.control.close()
        # Nothing is ever written under the trust root except the wake feed, and it is gone at the end.
        self.assertEqual([p for p in self.root.rglob('*') if p.is_file()], [])

    def tune(self, **values):
        for name, value in values.items():
            patch = mock.patch.object(self.C, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def sign(self):
        return self.control.messages.get(('platform_camera', 'viewing'))

    def sign_on_glass(self):
        row = self.sign()
        return row is not None and self.indicator.card_visible('platform_camera', 'viewing', row['revision'], self.control.generation)

    async def paint(self):
        """A fake renderer: ACKs whatever foreground card it has, like the kiosk does after painting."""
        while True:
            await asyncio.sleep(0.02)
            rows = [(k, r) for k, r in self.control.messages.items() if r['message']['placement'] != 'toast']
            card = ({'publisher': rows[-1][0][0], 'id': rows[-1][0][1], 'revision': rows[-1][1]['revision'],
                     'generation': self.control.generation, 'state': 'shown'} if rows and self.renderer_paints else None)
            self.indicator.acknowledge(0, 0, 'cleared', 'cleared', card)

    async def serve(self, reader, writer):
        """The fake helper. It records whether the sign was proven on glass when it was connected."""
        self.connects.append(self.sign_on_glass())
        self.seen_feed.append(self.feed.exists())
        try:
            writer.write(self.line)
            if self.line == OK:
                for chunk in self.script or []:
                    writer.write(chunk)
                await writer.drain()
                while True:
                    if self.script is None:
                        writer.write(part(self.frame))
                        await writer.drain()
                    try:
                        if await asyncio.wait_for(reader.read(1), self.interval) == b'':
                            break  # control hung up
                    except asyncio.TimeoutError:
                        pass
        except (ConnectionError, OSError):
            pass
        finally:
            self.hangups += 1
            writer.transport.abort()

    async def login(self):
        r = await self.client.post('/owner/login', json={'password': 'right'}, headers=self.headers)
        v = await r.json()
        return {**self.headers, 'Cookie': r.headers['Set-Cookie'].split(';')[0], 'X-CSRF-Token': v['csrf']}

    async def post(self, path, headers, value=None):
        r = await self.client.post(path, json={} if value is None else value, headers=headers)
        return r.status, await r.json()

    async def held(self):
        """Logged in, a view started and its stream open: (headers, view id, stream response)."""
        h = await self.login()
        status, value = await self.post('/owner/camera/view', h)
        self.assertEqual(status, 200, value)
        r = await self.client.get('/owner/camera/view/%s/stream' % value['view'], headers=h)
        self.assertEqual(r.status, 200)
        return h, value['view'], r

    async def read_frame(self, r):
        line = await r.content.readline()
        if line == b'':
            return None
        self.assertEqual(line, b'--lumenosframe\r\n')
        self.assertEqual(await r.content.readline(), b'Content-Type: image/jpeg\r\n')
        size = await r.content.readline()
        self.assertTrue(size.startswith(b'Content-Length: '), size)
        self.assertEqual(await r.content.readline(), b'\r\n')
        data = await r.content.readexactly(int(size.split(b':')[1]))
        self.assertEqual(await r.content.readexactly(2), b'\r\n')
        return data

    async def drained(self, r):
        """The stream ends (no frame after the loss beyond what was already on the wire)."""
        async def drain():
            while await self.read_frame(r) is not None:
                pass
        await asyncio.wait_for(drain(), 5)

    async def settle(self, done, why='did not settle'):
        for _ in range(200):
            if done():
                return
            await asyncio.sleep(0.02)
        self.fail(why)

    def audits(self, event):
        return [row[0] for row in self.control.tokens.db.execute('SELECT subject FROM audit WHERE event=? ORDER BY seq', (event,))]

    async def ended(self, reason, r=None, connected=True):
        """The view is over for `reason`: helper hung up on, sign going or gone, feed gone, audited once."""
        await self.settle(lambda: self.audits('camera.view.end') != [], 'view did not end')
        self.assertEqual(self.audits('camera.view.end'), [reason])
        if r is not None:
            await self.drained(r)
        if connected:
            await self.settle(lambda: self.hangups == len(self.connects), 'helper socket left open')
        row = self.sign()
        self.assertTrue(row is None or row['expires'] - self.control.clock() <= self.C.CARD_LINGER_S)
        self.assertFalse(self.feed.exists())


class Authority(Case):
    async def test_no_cookie_agent_key_missing_csrf_and_cross_site_get_nothing(self):
        key = self.control.create_key(self.control.owner_principal, 'agent', ['cards:write', 'state:read'], None)
        paths = (('POST', '/owner/camera/view'), ('GET', '/owner/camera/view/' + 'a' * 32 + '/stream'),
                 ('POST', '/owner/camera/view/' + 'a' * 32 + '/renew'), ('POST', '/owner/camera/view/' + 'a' * 32 + '/stop'))
        for method, path in paths:
            for headers in (self.headers, {'Host': 'mirror.test:8443', 'Authorization': 'Bearer ' + key['key']},
                            {**self.headers, 'Cookie': '__Host-lumenos=' + 'x' * 43, 'X-CSRF-Token': 'x'}):
                r = await self.client.request(method, path, json={}, headers=headers)
                self.assertIn(r.status, (401, 403), (method, path))
        h = await self.login()
        for method, path in paths:
            if method == 'POST':
                status, value = await self.post(path, {k: v for k, v in h.items() if k != 'X-CSRF-Token'})
                self.assertEqual((status, value['error']), (403, 'csrf_required'), path)
                status, value = await self.post(path, {**h, 'Origin': 'https://evil.test'})
                self.assertEqual((status, value['error']), (403, 'csrf_required'), path)
        self.assertEqual((self.connects, self.sign(), self.feed.exists(), self.audits('camera.view.start')), ([], None, False, []))

    async def test_cross_site_or_originless_stream_get_is_refused_and_does_not_take_the_stream(self):
        h, view, r = await self.held()
        self.assertIsNotNone(await self.read_frame(r))
        bare = {k: v for k, v in h.items() if k != 'Origin'}
        for headers in ({**h, 'Origin': 'https://evil.test'}, bare, {**bare, 'Sec-Fetch-Site': 'cross-site'}, {**bare, 'Sec-Fetch-Site': 'same-site'}):
            other = await self.client.get('/owner/camera/view/%s/stream' % view, headers=headers)
            self.assertEqual((other.status, (await other.json())['error']), (403, 'same_origin_required'))
        self.assertIsNotNone(await self.read_frame(r), 'the real stream goes on')
        r.close()
        await self.ended('stream_disconnected')

    async def test_an_img_request_without_origin_but_same_origin_fetch_metadata_is_served(self):
        h = await self.login()
        view = (await self.post('/owner/camera/view', h))[1]['view']
        img = {k: v for k, v in h.items() if k not in ('Origin', 'X-CSRF-Token')}
        r = await self.client.get('/owner/camera/view/%s/stream' % view, headers={**img, 'Sec-Fetch-Site': 'same-origin'})
        self.assertEqual(r.status, 200)
        self.assertEqual(await self.read_frame(r), JPEG)
        r.close()
        await self.ended('stream_disconnected')

    async def test_the_kiosk_socket_has_no_camera_route_and_only_its_peer_can_send_a_receipt(self):
        folder = Path(self.tmp.name)
        for name, uid, expect in (('kiosk.sock', os.getuid(), 404), ('other.sock', os.getuid() + 1, 403)):
            runner = web.AppRunner(R.create_kiosk_app(self.control, uid=uid), access_log=None)
            await runner.setup()
            self.addAsyncCleanup(runner.cleanup)
            await web.UnixSite(runner, str(folder / name)).start()
            async with ClientSession(connector=UnixConnector(path=str(folder / name))) as c:
                for method, path in (('POST', '/owner/camera/view'), ('GET', '/owner/camera/view/' + 'a' * 32 + '/stream')):
                    async with c.request(method, 'http://localhost' + path, json={}) as reply:
                        self.assertEqual(reply.status, expect, (name, path))
                if expect == 403:  # a stranger on the socket cannot claim the sign is painted
                    card = {'publisher': 'platform_camera', 'id': 'viewing', 'revision': 1, 'generation': self.control.generation, 'state': 'shown'}
                    async with c.post('http://localhost/ack', json={'indicator_seq': 0, 'voice_seq': 0, 'indicator': 'cleared', 'voice': 'cleared', 'card': card}) as reply:
                        self.assertEqual(reply.status, 403)

    async def test_an_agent_key_cannot_publish_the_sign_and_its_card_ends_the_view(self):
        key = self.control.create_key(self.control.owner_principal, 'agent', ['cards:write'], None)
        agent = {'Host': 'mirror.test:8443', 'Authorization': 'Bearer ' + key['key'], 'Idempotency-Key': 'k1'}
        card = {'schema': 1, 'id': 'viewing', 'type': 'text', 'title': 'Camera is being viewed', 'content': {'body': 'x'}}
        r = await self.client.post('/v1/show', json=card, headers=agent)
        self.assertEqual(r.status, 201)
        self.assertIsNone(self.sign(), 'an agent publishes under its key id, never as the platform')
        self.assertNotIn('platform_camera', [k[0] for k in self.control.messages])
        h, view, stream = await self.held()
        self.assertTrue(self.connects[-1])
        r = await self.client.post('/v1/show', json=card, headers={**agent, 'Idempotency-Key': 'k2'})
        self.assertEqual(r.status, 201)  # the newest foreground card retires the sign
        await self.ended('camera_sign_not_visible', stream)


class Start(Case):
    async def test_feed_then_sign_then_receipt_then_helper_then_frames_and_stop(self):
        h = await self.login()
        state = await self.client.get('/owner/state', headers=h)
        self.assertIs((await state.json())['capabilities']['camera_view'], True)
        status, value = await self.post('/owner/camera/view', h)
        self.assertEqual((status, set(value), value['lease_s'], value['max_s']), (200, {'view', 'lease_s', 'max_s'}, 6, 600))
        self.assertRegex(value['view'], r'^[0-9a-f]{32}$')
        self.assertEqual((self.connects, self.seen_feed), ([True], [True]), 'the helper was connected only with the sign proven on glass')
        row = self.sign()
        message = json.loads(json.dumps(row['message']))
        self.assertEqual((message['title'], message['placement'], message['dismissible'], message['ttl_s']),
                         ('Camera is being viewed', 'card', False, 618))
        # The kiosk page's frame rule: 0 < remaining_ms <= ttl_s * 1000, and the message never changes under a revision.
        entry = self.control.frame(self.control.kiosk_principal)['entries'][0]
        self.assertEqual(entry['publisher'], 'platform_camera')
        self.assertTrue(0 < entry['remaining_ms'] <= message['ttl_s'] * 1000)
        self.assertEqual(self.audits('camera.view.start'), [''])
        r = await self.client.get('/owner/camera/view/%s/stream' % value['view'], headers=h)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers['Content-Type'], 'multipart/x-mixed-replace; boundary=lumenosframe')
        self.assertEqual((r.headers['Cache-Control'], r.headers['X-Content-Type-Options'], r.headers['Referrer-Policy']), ('no-store', 'nosniff', 'no-referrer'))
        self.assertIn("default-src 'none'", r.headers['Content-Security-Policy'])
        self.assertIn('camera=()', r.headers['Permissions-Policy'])
        self.assertEqual(r.headers.get('Connection'), 'close')
        for _ in range(3):
            self.assertEqual(await self.read_frame(r), JPEG)
        self.assertEqual(await self.post('/owner/camera/view/%s/renew' % value['view'], h), (200, {'lease_s': 6}))
        self.assertEqual(self.control.frame(self.control.kiosk_principal)['entries'][0]['message'], message)
        self.assertEqual(await self.post('/owner/camera/view/%s/stop' % value['view'], h), (200, {'stopped': True}))
        await self.ended('stopped', r)
        after = self.sign()  # the same message, only the expiry moved earlier: the sign outlasts the helper's ffmpeg
        self.assertEqual((after['message'], after['revision']), (message, row['revision']))
        entry = self.control.frame(self.control.kiosk_principal)['entries'][0]
        self.assertTrue(0 < entry['remaining_ms'] <= self.C.CARD_LINGER_S * 1000)
        # Ended is final and idempotent.
        for op in ('stop', 'renew'):
            self.assertEqual(await self.post('/owner/camera/view/%s/%s' % (value['view'], op), h), (404, {'error': 'camera_view_gone', 'reason': 'stopped'}))
        again = await self.client.get('/owner/camera/view/%s/stream' % value['view'], headers=h)
        self.assertEqual(again.status, 404)
        self.assertEqual(await self.post('/owner/camera/view/%s/stop' % ('b' * 32), h), (404, {'error': 'camera_view_gone'}))
        self.assertEqual((self.audits('camera.view.end'), len(self.connects)), (['stopped'], 1))

    async def test_no_receipt_means_no_camera(self):
        self.tune(CARD_WAIT_S=0.3)
        h = await self.login()
        for awake, error in ((True, 'camera_sign_not_visible'), (False, 'display_asleep')):
            self.renderer_paints, self.awake = awake is False, awake  # asleep: painted but not known awake
            self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': error}))
            self.assertEqual((self.connects, self.sign(), self.feed.exists()), ([], None, False), error)
        self.assertEqual((self.audits('camera.view.start'), self.audits('camera.view.end')), (['', ''], ['camera_sign_not_visible', 'display_asleep']))

    async def test_the_wake_feed_is_written_first_and_while_waiting_for_the_sign(self):
        self.tune(CARD_WAIT_S=0.4)
        self.renderer_paints = False
        h = await self.login()
        pending = asyncio.create_task(self.post('/owner/camera/view', h))
        await self.settle(self.feed.exists)
        first = json.loads(self.feed.read_text())
        await self.settle(lambda: self.feed.exists() and json.loads(self.feed.read_text())['seq'] > first['seq'])
        self.assertEqual(self.connects, [])
        self.assertEqual((await pending)[0], 409)

    async def test_a_receipt_for_another_generation_or_revision_is_not_the_sign(self):
        self.tune(CARD_WAIT_S=0.3)
        self.renderer.cancel()
        h = await self.login()

        async def stale():
            while True:
                await asyncio.sleep(0.02)
                row = self.sign()
                if row is not None:
                    for card in ({'revision': row['revision'] + 1, 'generation': self.control.generation},
                                 {'revision': row['revision'], 'generation': 'f' * 32}):
                        self.indicator.acknowledge(0, 0, 'cleared', 'cleared', {'publisher': 'platform_camera', 'id': 'viewing', 'state': 'shown', **card})
        task = asyncio.create_task(stale())
        self.addCleanup(task.cancel)
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_sign_not_visible'}))
        self.assertEqual(self.connects, [])

    async def test_privacy_block_refuses_before_anything_is_shown(self):
        self.allowed = False
        h = await self.login()
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'privacy_camera_blocked'}))
        self.assertEqual((self.connects, self.sign(), self.feed.exists(), self.audits('camera.view.start')), ([], None, False, []))

    async def test_session_ended_while_waiting_for_the_sign_never_reaches_the_camera(self):
        self.tune(CARD_WAIT_S=1)
        self.renderer_paints = False
        h = await self.login()
        pending = asyncio.create_task(self.post('/owner/camera/view', h))
        await self.settle(lambda: self.sign() is not None)
        self.assertEqual((await self.post('/owner/logout', h))[0], 200)
        self.renderer_paints = True
        self.assertEqual(await pending, (401, {'error': 'owner_session_expired'}))
        self.assertEqual((self.connects, self.sign(), self.feed.exists()), ([], None, False))

    async def test_helper_lines_are_mapped_and_take_the_sign_down(self):
        h = await self.login()
        for line, error in ((b'{"ok":false,"error":"privacy_camera_blocked"}\n', 'privacy_camera_blocked'),
                            (b'{"ok":false,"error":"camera_unavailable"}\n', 'camera_unavailable'),
                            (b'{"ok":false,"error":"forbidden"}\n', 'camera_unavailable'),
                            (b'{"ok":false,"error":"<script>"}\n', 'camera_unavailable'),
                            (b'{"ok":true,"more":1}\n', 'camera_unavailable'), (b'{"ok":1}\n', 'camera_unavailable'),
                            (b'not json\n', 'camera_unavailable'), (b'', 'camera_unavailable'), (b'{"ok":true}', 'camera_unavailable'),
                            (b'x' * 70000 + b'\n', 'camera_unavailable')):
            self.control.buckets.clear()
            self.line = line
            self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': error}), line[:40])
            self.assertEqual((self.sign(), self.feed.exists()), (None, False))
        self.assertTrue(all(self.connects))
        self.helper.close()
        await self.helper.wait_closed()
        self.sock.unlink(missing_ok=True)
        self.control.buckets.clear()
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_unavailable'}))  # no socket at all
        self.assertEqual((self.sign(), self.feed.exists()), (None, False))

    async def test_starts_are_rate_limited(self):
        self.allowed = True
        self.line = b'{"ok":false,"error":"camera_unavailable"}\n'
        h = await self.login()
        replies = [(await self.post('/owner/camera/view', h))[0] for _ in range(7)]
        self.assertEqual(replies, [409] * 6 + [429])


class Custody(Case):
    async def test_receipt_gone_stale_stops_the_frames(self):
        with mock.patch.object(R.INDICATOR, 'ACK_FRESH_S', 0.3):
            h, view, r = await self.held()
            self.assertIsNotNone(await self.read_frame(r))
            self.renderer_paints = False  # the page says nothing is painted
            await self.ended('camera_sign_not_visible', r)

    async def test_renderer_gone_silent_stops_the_frames(self):
        with mock.patch.object(R.INDICATOR, 'ACK_FRESH_S', 0.3):
            h, view, r = await self.held()
            self.renderer.cancel()
            await self.ended('camera_sign_not_visible', r)

    async def test_sign_dismissed_from_the_kiosk_socket_ends_the_view(self):
        h, view, r = await self.held()
        self.control.dismiss(self.control.kiosk_principal, 'platform_camera', 'viewing', self.sign()['revision'])
        await self.ended('camera_sign_not_visible', r)

    async def test_display_not_awake_ends_the_view(self):
        h, view, r = await self.held()
        self.awake = False
        await self.ended('display_asleep', r)

    async def test_privacy_block_mid_view_ends_it(self):
        h, view, r = await self.held()
        self.allowed = False
        await self.ended('privacy_camera_blocked', r)

    async def test_logout_ends_the_view(self):
        h, view, r = await self.held()
        self.assertEqual((await self.post('/owner/logout', h))[0], 200)
        await self.ended('session_ended', r)

    async def test_a_new_login_replacing_the_session_ends_the_view(self):
        h, view, r = await self.held()
        again = await self.client.post('/owner/login', json={'password': 'right'}, headers=h)
        self.assertEqual(again.status, 200)
        await self.ended('session_ended', r)

    async def test_lease_lapse_ends_the_view_and_renew_keeps_it(self):
        self.tune(LEASE_S=0.5)
        h, view, r = await self.held()
        for _ in range(6):
            await asyncio.sleep(0.15)
            self.assertEqual((await self.post('/owner/camera/view/%s/renew' % view, h))[0], 200)
        self.assertEqual(self.audits('camera.view.end'), [])
        await self.ended('lease_lapsed', r)

    async def test_the_time_cap_ends_the_view_whatever_is_renewed(self):
        self.tune(MAX_S=0.6)
        h, view, r = await self.held()
        for _ in range(100):
            if (await self.post('/owner/camera/view/%s/renew' % view, h))[0] != 200:
                break
            await asyncio.sleep(0.05)
        await self.ended('max_time', r)

    async def test_stream_disconnect_ends_the_view(self):
        h, view, r = await self.held()
        self.assertIsNotNone(await self.read_frame(r))
        r.close()
        await self.ended('stream_disconnected')

    async def test_no_stream_attached_in_time_ends_the_view(self):
        self.tune(ATTACH_S=0.3)
        h = await self.login()
        self.assertEqual((await self.post('/owner/camera/view', h))[0], 200)
        await self.ended('stream_not_attached')

    async def test_frames_stopping_ends_the_view(self):
        self.script = [part(), part()]
        self.tune(FRAME_STALE_S=0.3)  # a helper that stays connected but sends nothing more
        h, view, r = await self.held()
        await self.ended('camera_unavailable', r)

    async def test_no_first_frame_ends_the_view(self):
        self.tune(FIRST_FRAME_S=0.3)
        self.script = []
        h, view, r = await self.held()
        await self.ended('camera_unavailable', r)

    async def test_helper_eof_after_ok_ends_the_view(self):
        h, view, r = await self.held()
        self.assertIsNotNone(await self.read_frame(r))
        self.helper.close()
        self.helper.close_clients()
        await self.ended('camera_unavailable', r)

    async def test_malformed_and_oversize_parts_end_the_view(self):
        h = await self.login()
        for bad in (part(boundary=b'other'), part(kind=b'text/html'), part(data=b'GIF89a' + JPEG), part(length=512 * 1024 + 1),
                    b'--lumenosview\r\nContent-type: image/jpeg\r\n\r\n' + JPEG, b'--lumenosview\r\n' + b'X' * 70000 + b'\r\n',
                    b'--lumenosview\r\nContent-type: image/jpeg\r\nContent-length: 8\r\nContent-length: 8\r\n\r\n',
                    b'--lumenosview\r\nContent-type: image/jpeg\r\nContent-length: -1\r\n\r\n', b'garbage with no line end'):
            self.control.buckets.clear()
            self.control.tokens.db.execute("DELETE FROM audit WHERE event='camera.view.end'")
            self.script = [part(), bad, part(b'\xff\xd8after')]
            status, value = await self.post('/owner/camera/view', h)
            self.assertEqual(status, 200, value)
            r = await self.client.get('/owner/camera/view/%s/stream' % value['view'], headers=h)
            frames = []
            while r.status == 200:  # 404 when the bad part was read before the stream was opened
                frame = await asyncio.wait_for(self.read_frame(r), 5)
                if frame is None:
                    break
                frames.append(frame)
            self.assertNotIn(b'\xff\xd8after', frames, 'nothing after a bad part is ever served')
            self.assertTrue(all(f == JPEG for f in frames), bad[:40])
            await self.ended('camera_unavailable')

    async def test_one_view_one_stream_and_only_the_session_that_started_it(self):
        h, view, r = await self.held()
        other = await self.login()
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_view_busy'}))
        self.assertEqual(await self.post('/owner/camera/view', other), (409, {'error': 'camera_view_busy'}))
        second = await self.client.get('/owner/camera/view/%s/stream' % view, headers=h)
        self.assertEqual((second.status, await second.json()), (409, {'error': 'camera_view_busy'}))
        stranger = await self.client.get('/owner/camera/view/%s/stream' % view, headers=other)
        self.assertEqual((stranger.status, await stranger.json()), (404, {'error': 'camera_view_gone'}))
        for op in ('renew', 'stop'):
            self.assertEqual(await self.post('/owner/camera/view/%s/%s' % (view, op), other), (404, {'error': 'camera_view_gone'}))
        self.assertEqual(await self.read_frame(r), JPEG)
        self.assertEqual((len(self.connects), self.audits('camera.view.end')), (1, []))
        self.assertEqual(await self.post('/owner/camera/view/%s/stop' % view, h), (200, {'stopped': True}))
        await self.ended('stopped', r)

    async def test_a_client_that_does_not_read_is_cut_off_and_holds_one_frame_at_most(self):
        self.tune(WRITE_TIMEOUT_S=0.5)
        self.frame, self.interval = b'\xff\xd8' + bytes(400 * 1024), 0.005
        h, view, r = await self.held()   # never read
        state = self.C_state()
        live = state['view']
        for _ in range(20):
            await asyncio.sleep(0.02)
            self.assertTrue(live['frame'] is None or len(live['frame']) <= self.C.FRAME_MAX)  # one latest frame, no queue
        await self.settle(lambda: self.audits('camera.view.end') != [], 'a stalled client kept the view')
        self.assertEqual(self.audits('camera.view.end'), ['stream_stalled'])
        r.close()
        await self.ended('stream_stalled')

    def C_state(self):
        return self.control.camera_view['state']

    async def test_a_slow_reader_gets_the_latest_frame_not_a_backlog(self):
        self.interval = 0.01
        h, view, r = await self.held()
        live = self.C_state()['view']
        await self.read_frame(r)
        await asyncio.sleep(0.5)
        produced = live['frames']
        for _ in range(3):
            await self.read_frame(r)
        self.assertGreater(produced, 20)
        r.close()
        await self.ended('stream_disconnected')

    async def test_end_is_idempotent_and_shutdown_ends_the_view(self):
        h, view, r = await self.held()
        camera = self.C_state()
        live = camera['view']
        await self.client.close()   # server shutdown
        self.assertEqual((live['ended'], live['reason'], camera['view']), (True, 'shutdown', None))
        camera_end = self.control.camera_view['end']
        camera_end(live, 'again')
        camera_end(live, 'and again')
        self.assertEqual(self.audits('camera.view.end'), ['shutdown'])
        await self.settle(lambda: self.hangups == 1, 'helper socket left open at shutdown')
        self.assertFalse(self.feed.exists())


class PrivacyHelper(unittest.IsolatedAsyncioTestCase):
    """Without the test seam the camera gate is asked of the root privacy helper's client (the
    gate directory is root-only), and anything but a clear `allowed: true` is a block."""
    async def test_the_privacy_helper_status_decides_and_fails_closed(self):
        class Privacy:
            def __init__(self):
                self.reply, self.calls = {'camera': {'allowed': False}, 'microphone': {'allowed': True}}, []

            async def request(self, value):
                self.calls.append(value)
                if isinstance(self.reply, Exception):
                    raise self.reply
                return self.reply
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'state').mkdir(mode=0o700)
            control = R.Control(Path(folder) / 'state', auth=Auth(), utc=lambda: 2000000000.)
            privacy = Privacy()
            connects = []

            async def connect():
                connects.append(1)
                raise OSError('no helper in this test')
            app = R.create_app(control, origin='https://mirror.test:8443', networks=['127.0.0.0/8'], privacy_client=privacy,
                               camera_view={'connect': connect, 'feed_path': Path(folder) / 'feed/camera-view.json', 'trust_root': Path(folder)})
            C = sys.modules['lumenos_camera_view']
            indicator = R.indicator_for(control)
            indicator.awake = lambda: True
            client = TestClient(TestServer(app), cookie_jar=DummyCookieJar())
            await client.start_server()
            try:
                headers = {'Host': 'mirror.test:8443', 'Origin': 'https://mirror.test:8443'}
                r = await client.post('/owner/login', json={'password': 'right'}, headers=headers)
                h = {**headers, 'Cookie': r.headers['Set-Cookie'].split(';')[0], 'X-CSRF-Token': (await r.json())['csrf']}
                with mock.patch.object(C, 'CARD_WAIT_S', 0.1):
                    for reply in ({'camera': {'allowed': False}}, {'camera': {'allowed': 1}}, {}, None, OSError('gone'), {'camera': {'allowed': True}}):
                        control.buckets.clear()
                        privacy.reply = reply
                        r = await client.post('/owner/camera/view', json={}, headers=h)
                        blocked = not (isinstance(reply, dict) and reply.get('camera', {}).get('allowed') is True)
                        # allowed: it goes on to the sign, which nobody paints here
                        self.assertEqual((r.status, (await r.json())['error']), (409, 'privacy_camera_blocked' if blocked else 'camera_sign_not_visible'), reply)
                        self.assertEqual(('platform_camera', 'viewing') in control.revisions, not blocked)
                self.assertEqual((privacy.calls, connects), ([{'op': 'status'}] * 6, []))
            finally:
                await client.close()
                control.close()


class WakeFeed(Case):
    def read(self):
        raw = self.feed.read_bytes()
        return raw, json.loads(raw)

    async def test_exact_fields_and_the_dimmers_own_reader_accepts_two_views_in_a_row(self):
        dim = load('dim_for_camera_view', ROOT / 'services/lumenos-dim/lumenos-dim.py')
        tracker = dim.FaceSleepTracker()
        cfg = {'CAMERA_VIEW_FILE': str(self.feed)}

        def decide():
            return dim.camera_view_decision(cfg, tracker=tracker, boot_id=BOOT, trust_root=str(self.root), owners=frozenset({os.getuid()}))
        self.assertEqual(decide(), {'view': False, 'status': 'missing'})
        h = await self.login()
        last = 0
        for _ in range(2):
            status, value = await self.post('/owner/camera/view', h)
            self.assertEqual(status, 200)
            raw, frame = self.read()
            self.assertEqual(set(frame), {'schema', 'boot_id', 'generation', 'seq', 'mono_ms', 'valid_for_ms', 'view'})
            self.assertEqual((frame['schema'], frame['boot_id'], frame['generation'], frame['valid_for_ms'], frame['view']),
                             (1, BOOT, self.control.generation, 3000, True))
            self.assertEqual(raw, (json.dumps(frame, sort_keys=True, separators=(',', ':')) + '\n').encode())
            self.assertTrue(type(frame['seq']) is int and type(frame['mono_ms']) is int)
            self.assertTrue(0 <= __import__('time').monotonic() * 1000 - frame['mono_ms'] <= 3000)
            self.assertTrue(dim.camera_view_valid(frame))
            info = self.feed.lstat()
            self.assertEqual((info.st_mode & 0o777, info.st_nlink), (0o644, 1))
            self.assertGreater(frame['seq'], last, 'seq never restarts within a generation')
            self.assertEqual(decide(), {'view': True, 'status': 'fresh'})
            await self.settle(lambda: self.read()[1]['seq'] >= frame['seq'] + 2)   # rewritten each period with a new seq and mono_ms
            later = self.read()[1]
            self.assertGreaterEqual(later['mono_ms'], frame['mono_ms'])
            self.assertEqual(decide(), {'view': True, 'status': 'fresh'})
            last = later['seq']
            self.assertEqual((await self.post('/owner/camera/view/%s/stop' % value['view'], h))[0], 200)
            self.assertFalse(self.feed.exists())
            self.assertEqual(decide(), {'view': False, 'status': 'missing'})
            last = self.control.camera_view['state']['seq']


class Parser(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.C = load('camera_view_parser_under_test', BASE / 'camera_view.py')

    async def parts(self, raw):
        reader = asyncio.StreamReader(limit=65536)
        reader.feed_data(raw)
        reader.feed_eof()
        out = []
        try:
            while True:
                out.append(await self.C.read_part(reader))
        except (self.C.Malformed, asyncio.IncompleteReadError, ValueError) as error:
            return out, type(error).__name__

    async def test_ffmpeg_shape_and_header_case(self):
        raw = part() + b'--lumenosview\r\nCONTENT-TYPE: image/jpeg\r\ncontent-length:%d\r\n\r\n' % len(JPEG) + JPEG + b'\r\n'
        self.assertEqual(await self.parts(raw), ([JPEG, JPEG], 'Malformed'))

    async def test_bounds(self):
        big = b'\xff\xd8' + bytes(512 * 1024 - 2)
        self.assertEqual((await self.parts(part(big)))[0], [big])
        self.assertEqual(await self.parts(part(big + b'x')), ([], 'Malformed'))
        self.assertEqual(await self.parts(part(length=len(JPEG) + 50)), ([], 'IncompleteReadError'))
        self.assertEqual(await self.parts(b'\r\n\r\n\r\n' + part()), ([], 'Malformed'))
        self.assertEqual(await self.parts(b'--lumenosview\r\nSet-Cookie: a=b\r\nContent-type: image/jpeg\r\nContent-length: 4\r\n\r\n'), ([], 'Malformed'))

    def test_reply_line(self):
        self.assertIsNone(self.C.helper_reply(OK))
        for raw, code in ((b'{"ok":false,"error":"privacy_camera_blocked"}\n', 'privacy_camera_blocked'), (b'{"ok":false,"error":"forbidden"}\n', 'camera_unavailable'),
                          (b'{"ok":false}\n', 'camera_unavailable'), (b'', 'camera_unavailable'), (b'[]\n', 'camera_unavailable'), (b'{"ok":"true"}\n', 'camera_unavailable')):
            self.assertEqual(self.C.helper_reply(raw), code, raw)


CHILD = r'''
import os, sys, time
payload = b'\xff\xd8' + bytes(range(256)) * 4 + b'\xff\xd9'
for i in range(3):
    os.write(1, b'--lumenosview\r\nContent-type: image/jpeg\r\nContent-length: %d\r\n\r\n' % len(payload) + payload + b'\r\n')
time.sleep(60)
'''


class RealHelper(unittest.IsolatedAsyncioTestCase):
    """The control side's reader against the real camera helper (its ffmpeg replaced by a child
    that prints the same mpjpeg shape), so the two ends of the socket are proven together."""
    async def test_ok_line_frames_and_hang_up(self):
        helper = load('camera_view_helper_for_control', BASE / 'camera-view-helper.py')
        C = load('camera_view_against_helper', BASE / 'camera_view.py')
        with tempfile.TemporaryDirectory() as folder:
            child = Path(folder) / 'child.py'
            child.write_text(CHILD)
            with mock.patch.object(helper, 'control_uid', lambda: os.getuid()), mock.patch.object(helper, 'camera_allowed', lambda: True), \
                    mock.patch.object(helper, 'DEVICE', '/dev/null'), mock.patch.object(helper, 'ARGV', [sys.executable, '-I', str(child)]):
                peer, ours = socket.socketpair()
                result = []
                thread = threading.Thread(target=lambda fd: result.append(helper.main(fd)), args=(ours.detach(),), daemon=True)
                thread.start()
                reader, writer = await asyncio.open_unix_connection(sock=peer, limit=65536)
                self.assertIsNone(C.helper_reply(await asyncio.wait_for(reader.readline(), 5)))
                for _ in range(3):
                    self.assertEqual(await asyncio.wait_for(C.read_part(reader), 5), JPEG)
                writer.transport.abort()   # how control stops a view
                await asyncio.to_thread(thread.join, 5)
                self.assertFalse(thread.is_alive(), 'the helper outlived the hang-up')


if __name__ == '__main__':
    unittest.main()
