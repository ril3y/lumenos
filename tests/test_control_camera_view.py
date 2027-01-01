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
import errno
import tempfile
import threading
import time
import types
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
LATE = b'\xff\xd8' + b'late' * 64 + b'\xff\xd9'   # a frame the helper makes only after the sign was lost
BOOT = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
FAST = {'CUSTODY_POLL_S': 0.05, 'FEED_PERIOD_S': 0.05, 'PRIVACY_POLL_S': 0.05, 'SIGN_SETTLE_S': 0.05}


def part(data=JPEG, kind=b'image/jpeg', length=None, boundary=b'lumenosview'):
    return b'--%s\r\nContent-type: %s\r\nContent-length: %d\r\n\r\n' % (boundary, kind, len(data) if length is None else length) + data + b'\r\n'


class Auth:
    def __init__(self):
        self.epoch, self.checks = 'epoch', 0

    async def check(self, password=None):
        self.checks += password is None
        return self.epoch if password in (None, 'right') else None


class Privacy:
    """The root privacy helper's client as the owner's Privacy route sees it."""
    def __init__(self):
        self.calls, self.fail = [], None

    async def request(self, value):
        self.calls.append(value)
        if self.fail is not None:
            raise self.fail
        return {'camera': {'allowed': False}, 'microphone': {'allowed': False}}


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
        self.allowed, self.awake, self.renderer_paints, self.panel = True, True, True, True
        self.line, self.script, self.interval, self.frame = OK, None, 0.02, JPEG
        self.connects, self.hangups, self.seen_feed, self.on_connect = [], 0, [], None
        self.privacy_client = Privacy()
        self.connected_at, self.receipt_at, self.asked, self.privacy_delay = [], None, 0, 0
        self.helper_writers = []
        self.helper = await asyncio.start_unix_server(self.serve, str(self.sock))
        self.control = R.Control(top / 'state', auth=Auth(), utc=lambda: 2000000000.)
        self.origin = 'https://mirror.test:8443'
        self.headers = {'Host': 'mirror.test:8443', 'Origin': self.origin}

        async def connect():
            pair = await self.C.connect_helper(str(self.sock), peer_uid=os.getuid())
            if self.on_connect is not None:  # something happens while control awaits the helper
                await self.on_connect()
            return pair

        async def privacy():
            self.asked += 1
            await asyncio.sleep(self.privacy_delay)
            if isinstance(self.allowed, Exception):
                raise self.allowed
            return self.allowed
        app = R.create_app(self.control, origin=self.origin, networks=['127.0.0.0/8'], privacy_client=self.privacy_client,
                           camera_view={'connect': connect, 'privacy': privacy, 'feed_path': self.feed, 'trust_root': self.root,
                                        'panel_lit': lambda: self.panel_lit()})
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

    def panel_lit(self):
        """The root dimmer's applied-light evidence as control reads it (class Night: the real record)."""
        return self.panel

    def close_helper_clients(self):  # asyncio.Server.close_clients() needs Python 3.13
        for writer in self.helper_writers:
            writer.transport.abort()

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
            if self.receipt_at is None and card is not None and card['publisher'] == 'platform_camera':
                self.receipt_at = asyncio.get_running_loop().time()

    async def serve(self, reader, writer):
        self.helper_writers.append(writer)
        """The fake helper. It records whether the sign was proven on glass when it was connected."""
        self.connects.append(self.sign_on_glass())
        self.connected_at.append(asyncio.get_running_loop().time())
        self.seen_feed.append(self.feed.exists())
        try:
            if self.line is None:  # connected, and no line ever comes
                await reader.read(1)
                return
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
        if row is None:  # the wake feed goes with the sign, not before it
            self.assertFalse(self.feed.exists())

    def lingers(self):
        """The sign is still up, on its short remaining time, and the wake feed with it."""
        row = self.sign()
        self.assertIsNotNone(row, 'the sign was taken down at once although the helper may still hold the camera')
        self.assertTrue(0 < row['expires'] - self.control.clock() <= self.C.CARD_LINGER_S)
        self.assertTrue(self.feed.exists())

    async def all_dark(self):
        """The lingering sign runs out, and only then the wake feed stops."""
        await self.settle(lambda: not self.feed.exists(), 'the wake feed never stopped')
        self.control.expire()
        self.assertIsNone(self.sign(), 'the wake feed stopped before the sign was gone')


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

    async def test_helper_lines_are_mapped_and_the_sign_lingers_after_any_connect_attempt(self):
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
            self.lingers()
        self.assertTrue(all(self.connects))
        self.helper.close()
        await self.helper.wait_closed()
        self.sock.unlink(missing_ok=True)
        self.control.buckets.clear()
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_unavailable'}))  # no socket at all
        self.lingers()
        self.tune(CARD_LINGER_S=0.2)  # only the wait below: the sign's expiry is already set
        self.control.messages[('platform_camera', 'viewing')]['expires'] = self.control.clock() + 0.2
        await self.all_dark()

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
        self.close_helper_clients()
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


class SignOutlastsCamera(Case):
    """The sign must outlast the camera: from the first attempt to reach the helper, every end
    leaves the sign (and the wake feed) up for the linger."""
    async def test_a_start_refused_while_the_last_helper_is_still_stopping_keeps_the_sign(self):
        h, view, r = await self.held()
        await self.read_frame(r)
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % view, h))[0], 200)
        self.lingers()
        self.line = b''   # systemd MaxConnections=1 while the old instance is alive: accepted, closed, no line
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_unavailable'}))
        self.lingers()
        self.assertEqual(self.audits('camera.view.end'), ['stopped', 'camera_unavailable'])

    async def test_a_start_refused_before_the_helper_keeps_the_last_views_lingering_sign(self):
        h, view, r = await self.held()
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % view, h))[0], 200)
        self.awake = False   # the next start gets no further than its own sign
        self.tune(CARD_WAIT_S=0.2)
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'display_asleep'}))
        self.assertEqual(len(self.connects), 1)
        self.lingers()

    async def test_a_helper_that_connects_and_never_answers_keeps_the_sign(self):
        self.tune(CONNECT_TIMEOUT_S=0.3)
        self.line = None
        h = await self.login()
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_unavailable'}))
        self.assertEqual(self.connects, [True])
        self.lingers()
        await self.settle(lambda: self.hangups == 1, 'helper socket left open')

    async def test_the_wake_feed_is_written_until_the_lingering_sign_is_gone(self):
        self.tune(CARD_LINGER_S=0.6)
        h, view, r = await self.held()
        live = self.control.camera_view['state']['view']
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % view, h))[0], 200)
        await self.ended('stopped', r)
        self.lingers()
        seq = json.loads(self.feed.read_text())['seq']
        await self.settle(lambda: self.feed.exists() and json.loads(self.feed.read_text())['seq'] >= seq + 3, 'the feed was not written while the sign lingered')
        self.assertIsNotNone(self.sign())
        await self.all_dark()
        await self.settle(lambda: live['feed'].done() and all(task.done() for task in live['tasks']), 'a task of the ended view is still running')
        self.assertIsNone(self.control.camera_view['state']['feed'])
        seq = self.control.camera_view['state']['seq']
        await asyncio.sleep(0.2)
        self.assertEqual((self.control.camera_view['state']['seq'], self.feed.exists()), (seq, False), 'the feed was written after it stopped')

    async def test_the_wake_feed_stops_when_the_lingering_sign_is_taken_away(self):
        h, view, r = await self.held()
        live = self.control.camera_view['state']['view']
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % view, h))[0], 200)
        self.lingers()
        self.control.dismiss(self.control.kiosk_principal, 'platform_camera', 'viewing', self.sign()['revision'])
        await self.settle(lambda: not self.feed.exists() and live['feed'].done(), 'the feed outlived the sign')

    async def test_shutdown_stops_the_wake_feed_of_a_lingering_sign(self):
        h, view, r = await self.held()
        live = self.control.camera_view['state']['view']
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % view, h))[0], 200)
        self.lingers()
        await self.client.close()   # server shutdown
        self.assertFalse(self.feed.exists())
        await self.settle(lambda: live['feed'].done(), 'the feed task survived shutdown')
        seq = self.control.camera_view['state']['seq']
        await asyncio.sleep(0.2)
        self.assertEqual((self.control.camera_view['state']['seq'], self.feed.exists()), (seq, False))

    async def test_a_new_view_takes_the_wake_feed_over_from_a_lingering_sign(self):
        h, view, r = await self.held()
        first = self.control.camera_view['state']['view']
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % view, h))[0], 200)
        status, value = await self.post('/owner/camera/view', h)
        self.assertEqual(status, 200, value)
        second = self.control.camera_view['state']['view']
        await self.settle(lambda: first['feed'].done())
        self.assertTrue(self.feed.exists())
        self.assertIs(self.control.camera_view['state']['feed'], second['feed'])
        seq = json.loads(self.feed.read_text())['seq']
        await self.settle(lambda: json.loads(self.feed.read_text())['seq'] > seq)


class SignFullyVisibleFirst(Case):
    """The receipt arrives while the sign is still fading in: the camera waits for it to settle,
    and checks everything again before it is touched."""
    async def test_the_helper_is_connected_only_after_the_sign_has_settled(self):
        fresh = load('camera_view_settle_default', BASE / 'camera_view.py')
        self.assertEqual(fresh.SIGN_SETTLE_S, 0.6)
        self.tune(SIGN_SETTLE_S=fresh.SIGN_SETTLE_S)
        h = await self.login()
        status, value = await self.post('/owner/camera/view', h)
        self.assertEqual(status, 200, value)
        self.assertEqual(self.connects, [True])
        self.assertGreaterEqual(self.connected_at[0] - self.receipt_at, 0.6)
        self.assertEqual(self.asked, 2, 'privacy is asked again after the settle')
        self.assertEqual(await self.post('/owner/camera/view/%s/stop' % value['view'], h), (200, {'stopped': True}))

    async def test_light_that_breaks_while_the_sign_settles_starts_the_settle_again(self):
        """The settle is 0.6 s of sign and light together without a break, not 0.6 s in total."""
        self.tune(SIGN_SETTLE_S=0.6)
        h = await self.login()
        pending = asyncio.create_task(self.post('/owner/camera/view', h))
        await self.settle(lambda: self.receipt_at is not None)
        await asyncio.sleep(0.35)
        self.panel = False                                              # the root record stops saying lit for a moment
        await asyncio.sleep(0.1)
        self.assertEqual((self.connects, pending.done()), ([], False))
        self.panel = True
        relit = asyncio.get_running_loop().time()
        status, value = await pending
        self.assertEqual((status, self.connects), (200, [True]), value)
        self.assertGreaterEqual(self.connected_at[0] - relit, 0.6 - 0.05)
        self.assertEqual(await self.post('/owner/camera/view/%s/stop' % value['view'], h), (200, {'stopped': True}))

    async def test_light_that_comes_late_does_not_stretch_the_wait(self):
        """Drive the route through a late wake with no wall-clock timing tolerance."""
        self.tune(SIGN_SETTLE_S=0.6, CARD_WAIT_S=0.8)
        self.panel = False
        h = await self.login()
        wait = self.C.sign_lit_and_settled
        ticks = []

        async def simulated(view, visible, clock, sleep):
            now = 0.0

            async def advance(delay):
                nonlocal now
                if not ticks:
                    # Acknowledge this exact sign before the backlight comes on.
                    card = dict(publisher='platform_camera', id='viewing', revision=view['revision'],
                                generation=self.control.generation, state='shown')
                    self.indicator.acknowledge(0, 0, 'cleared', 'cleared', card)
                    self.panel = True
                    self.assertTrue(visible())
                    now = 0.5
                else:
                    self.assertLessEqual(now + delay, 0.8)
                    now += delay
                ticks.append(now)

            return await wait(view, visible, lambda: now, advance)

        with mock.patch.object(self.C, 'sign_lit_and_settled', simulated):
            self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_sign_not_visible'}))
        self.assertEqual(ticks[-1], 0.8)
        self.assertEqual((self.connects, self.sign(), self.feed.exists()), ([], None, False))

    async def test_settle_deadline_precedes_success_even_on_a_delayed_poll(self):
        self.tune(CARD_WAIT_S=1, SIGN_SETTLE_S=0.6)
        for resume, read_cost, accepted in ((0.75, 0, True), (1, 0, False), (1.2, 0, False), (0.75, 0.5, False)):
            with self.subTest(resume=resume, read_cost=read_cost):
                now = 0

                async def advance(delay):
                    nonlocal now
                    self.assertEqual(now, 0)
                    now = resume

                def visible():
                    nonlocal now
                    if now:
                        now += read_cost
                    return True

                result = await self.C.sign_lit_and_settled({'ended': False}, visible, lambda: now, advance)
                self.assertIs(result, accepted)

    async def test_a_receipt_lost_while_the_sign_settles_refuses_and_never_reaches_the_helper(self):
        self.tune(SIGN_SETTLE_S=0.6)
        with mock.patch.object(R.INDICATOR, 'ACK_FRESH_S', 0.2):
            h = await self.login()
            pending = asyncio.create_task(self.post('/owner/camera/view', h))
            await self.settle(lambda: self.receipt_at is not None)
            self.renderer_paints = False   # the page says the sign is no longer painted
            self.assertEqual(await pending, (409, {'error': 'camera_sign_not_visible'}))
        self.assertEqual((self.connects, self.sign(), self.feed.exists()), ([], None, False))
        self.assertEqual(self.audits('camera.view.end'), ['camera_sign_not_visible'])

    async def test_asleep_session_or_privacy_lost_while_the_sign_settles_refuses(self):
        self.tune(SIGN_SETTLE_S=0.4)
        for n, (error, status) in enumerate((('display_asleep', 409), ('privacy_camera_blocked', 409), ('owner_session_expired', 401))):
            self.control.buckets.clear()
            self.awake, self.allowed, self.receipt_at = True, True, None
            h = await self.login()
            pending = asyncio.create_task(self.post('/owner/camera/view', h))
            await self.settle(lambda: self.receipt_at is not None)
            if n == 0:
                self.awake = False
            elif n == 1:
                self.allowed = False
            else:
                self.assertEqual((await self.post('/owner/logout', h))[0], 200)
            self.assertEqual(await pending, (status, {'error': error}))
            self.assertEqual((self.connects, self.sign(), self.feed.exists()), ([], None, False), error)

    async def test_the_face_sleep_hours_are_not_refused_up_front_the_wake_feed_goes_first(self):
        """Owner decision 2027-01-01: Sleep is for the display at rest. The start goes on exactly as
        in the day (feed, sign, wait for the receipt); it is refused only when the screen is never
        known lit, and then nothing is left. (class Night runs the real policy chain.)"""
        self.tune(CARD_WAIT_S=0.3)
        feed = {'schema': 1, 'boot_id': BOOT, 'generation': self.control.generation, 'seq': 1, 'mono_ms': int(self.control.clock() * 1000),
                'valid_for_ms': 3000, 'active': True, 'asleep': True, 'page': 'home', 'why': 'sleep', 'wake': 'none', 'mode': 'off'}
        self.control.face_sleep.published(feed)
        self.assertEqual(self.control.face_sleep.current()['mode'], 'off')
        self.renderer_paints, self.awake = False, False
        h = await self.login()
        write, writes = self.C.FEED.AtomicFeed.write, []
        with mock.patch.object(self.C.FEED.AtomicFeed, 'write', autospec=True, side_effect=lambda feed, value: (writes.append(self.sign() is None), write(feed, value))[1]):
            self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'display_asleep'}))
        self.assertTrue(writes and writes[0] is True, 'the wake feed is written before the sign is published')
        self.assertEqual((self.connects, self.sign(), self.feed.exists(), self.asked), ([], None, False, 1))
        self.assertEqual((self.audits('camera.view.start'), self.audits('camera.view.end')), ([''], ['display_asleep']))
        self.awake = self.renderer_paints = True                      # the screen came on for the feed: the view starts
        status, value = await self.post('/owner/camera/view', h)
        self.assertEqual((status, self.connects), (200, [True]))
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % value['view'], h))[0], 200)
        await self.all_dark()


class Night(Case):
    """The face Sleep window with the real chain on files: control's wake feed -> the real
    lumenos-dim display_state -> the UI-state record (the bridge copies the policy's answer) ->
    the real indicator.DisplayState -> the receipt. The fake renderer paints and ACKs only while
    that record says awake, as the kiosk page does. Nothing here tells control the screen is on."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tune(CARD_LINGER_S=0.4)
        self.D = load('dim_night', ROOT / 'services/lumenos-dim/lumenos-dim.py')
        self.U = load('ui_state_night', ROOT / 'ui/lumenos-ui/lumenos-ui-state.py')
        for name in ('presence', 'health', 'ambient-dark'):
            (self.root / name).write_text('0')
        self.ui_state = self.root / 'ui-state.json'
        self.face_feed = self.run / 'face-sleep.json'
        self.cfg = dict(self.D.DEFAULTS, PRESENCE_FILE=str(self.root / 'presence'), SOURCE_HEARTBEAT_FILE=str(self.root / 'health'),
                        AMBIENT_FILE=str(self.root / 'ambient-dark'), SETTINGS_FILE=str(self.root / 'none.json'), MANUAL_WAKE_FILE=str(self.root / 'none2.json'),
                        FACE_SLEEP_FILE=str(self.face_feed), CAMERA_VIEW_FILE=str(self.feed), FACE_SLEEP_OWNER='nobody-such-user')
        seam = dict(trust_root=str(self.root), owners=frozenset({os.getuid()}))
        for name in ('face_sleep_decision', 'camera_view_decision'):
            self.D.__dict__[name] = (lambda real: lambda cfg, monotonic=None, **kw: real(cfg, monotonic, **seam, **kw))(getattr(self.D, name))
        self.sleeping, self.bridge_runs, self.kiosk_runs, self.lit, self.records = True, True, True, [], 0
        self.start_root_dimmer(Path(self.tmp.name))
        self.face_out = self.C.FEED.AtomicFeed(self.face_feed, trust_root=self.root, generation=self.control.generation)
        self.indicator.awake = R.INDICATOR.DisplayState(self.ui_state, owners={os.getuid()}, utc=self.control._utc, clock=self.control.clock)
        self.renderer.cancel()
        self.renderer = asyncio.create_task(self.paint())
        self.policy = asyncio.create_task(self.bridge())
        await self.settle(lambda: self.records >= 3 and self.backlight() == ('4', '0') and not self.panel_lit(), 'the root dimmer never powered the panel down')
        self.assertEqual((self.record()['awake'], self.record()['quietReason'], self.indicator.awake(), self.indicator.lit(True)), (False, 'face-sleep', False, False))
        self.assertFalse(self.panel_lit())

    def start_root_dimmer(self, top):
        """The REAL lumenos-dim main() (its own module instance and replay guards, as its own
        process has) on mock backlight files, publishing its read-back record under the trust
        root. Seams: config, clock/sleep (so it can be stopped), signals, the UI replica read,
        a 20 ms poll, no ramp, no Off grace, and `write_fails(path)` to make a backlight write fail."""
        self.bl = top / 'backlight'
        self.bl.mkdir()
        for name, value in (('max_brightness', '100'), ('brightness', '100'), ('bl_power', '0')):
            (self.bl / name).write_text(value)
        (self.root / 'run/lumenos').mkdir()
        os.chmod(self.root / 'run/lumenos', 0o755)
        self.evidence = self.root / 'run/lumenos/backlight.json'
        self.panel_reader = R.INDICATOR.PanelState(self.evidence, owners={os.getuid()}, trust_root=self.root, clock=self.control.clock)
        self.write_fails, self.failed_writes = (lambda path: False), []
        DM = self.DM = load('dim_night_root', ROOT / 'services/lumenos-dim/lumenos-dim.py')
        seam = dict(trust_root=str(self.root), owners=frozenset({os.getuid()}))
        for name in ('face_sleep_decision', 'camera_view_decision'):
            DM.__dict__[name] = (lambda real: lambda cfg, monotonic=None, **kw: real(cfg, monotonic, **seam, **kw))(getattr(DM, name))
        cfg = dict(self.cfg, BACKLIGHT_PATH=str(self.bl), BACKLIGHT_STATE_FILE=str(self.evidence), POLL_MS='20', RAMP_MS='0')
        self.dimmer_stop = stop = threading.Event()

        class Stopped(Exception):
            pass

        def sleep(seconds):
            if stop.wait(seconds):
                raise Stopped()

        def opened(path, mode='r', *args, **kwargs):
            if 'w' in mode and Path(path).parent == self.bl and self.write_fails(Path(path).name):
                self.failed_writes.append(Path(path).name)
                raise OSError('simulated backlight write failure')
            return open(path, mode, *args, **kwargs)

        def replica(cfg):
            try:
                return self.record()
            except (OSError, ValueError):
                return None
        DM.load_conf, DM.open, DM.read_ui_replica, DM.FACE_OFF_GRACE_S = (lambda path: cfg), opened, replica, 0
        DM.sys = types.SimpleNamespace(argv=['dim'], stderr=open(os.devnull, 'w'), exit=sys.exit)
        DM.signal = types.SimpleNamespace(signal=lambda *args: None, SIGINT=2, SIGTERM=15)
        DM.time = types.SimpleNamespace(time=time.time, monotonic=time.monotonic, sleep=sleep)

        def run():
            try:
                DM.main()
            except Stopped:
                pass
        self.root_dimmer = asyncio.create_task(asyncio.to_thread(run))

    async def stop_root_dimmer(self):
        self.dimmer_stop.set()
        await self.root_dimmer

    def backlight(self):
        """(bl_power, brightness) as the mock panel's own files say."""
        return (self.bl / 'bl_power').read_text().strip(), (self.bl / 'brightness').read_text().strip()

    def panel_lit(self):
        reader = getattr(self, 'panel_reader', None)
        return reader is not None and reader()

    async def asyncTearDown(self):
        self.policy.cancel()
        await self.stop_root_dimmer()
        DM_err = self.DM.sys.stderr
        DM_err.close()
        for path in (self.ui_state, self.face_feed, self.evidence, self.root / 'presence', self.root / 'health', self.root / 'ambient-dark'):
            path.unlink(missing_ok=True)
        await super().asyncTearDown()

    def sign_on_glass(self):
        """As the camera view asks: the receipt, on a screen the policy lit (an owner wake counts)."""
        row = self.sign()
        return row is not None and self.indicator.card_visible('platform_camera', 'viewing', row['revision'], self.control.generation, owner_wake=True)

    def record(self):
        return json.loads(self.ui_state.read_text())

    def sign_painted(self):
        """The page's receipt for the sign is in (whatever the panel is doing)."""
        row, card = self.sign(), self.indicator.ack.get('card')
        return bool(row and card and card['publisher'] == 'platform_camera' and card['revision'] == row['revision'] and card['state'] == 'shown')

    async def agent_card(self, ttl_s=5):
        if getattr(self, 'agent', None) is None:
            key = self.control.create_key(self.control.owner_principal, 'agent', ['cards:write'], None)
            self.agent, self.cards = {'Host': 'mirror.test:8443', 'Authorization': 'Bearer ' + key['key']}, 0
        self.cards += 1
        card = {'schema': 1, 'id': 'note', 'type': 'text', 'title': 'A note from an agent', 'ttl_s': ttl_s, 'content': {'body': 'x'}}
        r = await self.client.post('/v1/show', json=card, headers={**self.agent, 'Idempotency-Key': 'night-%d' % self.cards})
        self.assertEqual(r.status, 201)

    def dimmer(self):
        """What the root dimmer's policy read says right now."""
        return self.D.display_state(self.cfg)

    async def bridge(self):
        """The face Sleep publisher (an off frame, or pass in the day) and lumenos-ui-state, 25 times a second."""
        seq = 0
        while True:
            seq += 1
            now = self.control.clock()
            sleep = ({'active': True, 'asleep': True, 'why': 'sleep', 'wake': 'none', 'mode': 'off'} if self.sleeping else
                     {'active': False, 'asleep': False, 'why': 'home', 'wake': 'none', 'mode': 'pass'})
            frame = {'schema': 1, 'boot_id': BOOT, 'generation': self.control.generation, 'seq': seq, 'mono_ms': int(now * 1000),
                     'valid_for_ms': 3000, 'page': 'home', **sleep}
            self.face_out.write(frame)
            self.control.face_sleep.published(frame)                    # as face_sleep.publish does after each write
            (self.root / 'presence').write_text(str(__import__('time').time()))     # someone is moving the whole time
            (self.root / 'health').write_text(str(now))
            if self.bridge_runs:
                state = self.U.compute(policy=self.D, config=self.cfg)
                state['ts'] = self.control._utc() + (seq % 100) / 100
                if getattr(self, 'forge', False):   # what the unprivileged UI user could write: not evidence
                    state['backlight'] = {'schema': 1, 'boot_id': BOOT, 'generation': 'f' * 32, 'seq': seq, 'mono_ms': int(now * 1000), 'valid_for_ms': 3000,
                                          'mode': 'full', 'power': 'on', 'brightness': 100, 'level': 100, 'max_brightness': 100, 'lit': True}
                    state['backlightApplied'] = state['lit'] = True
                self.lit.append((state['awake'], state['backlightMode']))
                tmp = self.ui_state.with_name('.ui-state.tmp')
                tmp.write_text(json.dumps(state))
                os.chmod(tmp, 0o644)
                os.replace(tmp, self.ui_state)
                self.records += 1
            await asyncio.sleep(0.04)

    async def paint(self):
        """The kiosk page: it shows (and acknowledges) a card only while the UI-state record says awake."""
        while True:
            await asyncio.sleep(0.02)
            try:
                awake = self.kiosk_runs and self.record()['awake'] is True
            except (OSError, ValueError):
                awake = False
            rows = [(k, r) for k, r in self.control.messages.items() if r['message']['placement'] != 'toast']
            card = ({'publisher': rows[-1][0][0], 'id': rows[-1][0][1], 'revision': rows[-1][1]['revision'],
                     'generation': self.control.generation, 'state': 'shown'} if rows and awake else None)
            self.indicator.acknowledge(0, 0, 'cleared', 'cleared', card)

    async def asleep_again(self):
        await self.all_dark()
        got = self.dimmer()
        self.assertEqual((got['mode'], got['awake'], got['quietReason'], got['ownerWake']), ('off', False, 'face-sleep', None))
        await self.settle(lambda: self.record()['awake'] is False and not self.indicator.lit(True), 'the UI state never went back to asleep')
        self.assertEqual(self.record()['quietReason'], 'face-sleep')
        self.assertNotIn('ownerWake', self.record()['faceSleep'])
        await self.settle(lambda: self.backlight() == ('4', '0') and not self.panel_lit(), 'the panel was left lit: %r' % (self.backlight(),))

    async def test_a_view_in_sleep_hours_wakes_the_screen_proves_the_sign_then_sleeps_again(self):
        face_before = json.dumps(self.control.stored_face(), sort_keys=True)
        h, view, r = await self.held()
        self.assertEqual((self.connects, self.seen_feed), ([True], [True]), 'the helper was connected only with the sign proven on a lit screen')
        self.assertEqual(await self.read_frame(r), JPEG)
        got = self.dimmer()
        self.assertEqual((got['mode'], got['awake'], got['ownerWake'], got['faceSleep']['mode']), ('full', True, 'camera-view', 'off'))
        record = self.record()
        self.assertEqual((record['awake'], record['backlightMode'], record['quiet'], record['faceSleep']['mode'], record['faceSleep']['ownerWake']),
                         (True, 'full', False, 'off', 'camera-view'))
        # The screen is merely on: everything else still answers as in Sleep hours.
        self.assertEqual((self.indicator.awake(), self.indicator.lit(), self.indicator.lit(True)), (False, False, True))
        row = self.sign()
        self.assertFalse(self.indicator.card_visible('platform_camera', 'viewing', row['revision'], self.control.generation), 'the apps\' receipt rule is the strict one')
        self.assertIs((await (await self.client.get('/owner/state', headers=h)).json())['display_awake'], False)
        with self.assertRaises(R.INDICATOR.IndicatorError):
            await self.indicator.lease('mic-listening', 4)
        self.assertEqual((await self.post('/owner/camera/view/%s/renew' % view, h))[0], 200)
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % view, h))[0], 200)
        await self.ended('stopped', r)
        self.lingers()
        self.assertEqual(self.dimmer()['mode'], 'full', 'lit while the sign lingers')
        await self.asleep_again()
        self.assertEqual(json.dumps(self.control.stored_face(), sort_keys=True), face_before, 'the owner\'s saved schedule is untouched')
        self.assertEqual((self.audits('camera.view.start'), self.audits('camera.view.end')), ([''], ['stopped']))

    # ---- applied light: the policy's intent is not enough ----
    async def test_a_failed_unblank_is_retried_and_the_camera_waits_for_real_light(self):
        """The power write fails for a while after the wake: the page paints the sign and sends
        its receipt on a dark panel. No helper until the files read back on/full, and the settle
        counts from that moment, not from the receipt."""
        self.tune(SIGN_SETTLE_S=0.3, CARD_WAIT_S=8)
        def fails(name):
            return name == 'bl_power' and self.feed.exists() and time.monotonic() < self.fail_until
        self.fail_until = time.monotonic() + 3600
        self.write_fails = fails
        seen = {}

        async def connecting():
            seen['files'], seen['lit'] = self.backlight(), self.panel_lit()
        self.on_connect = connecting
        h = await self.login()
        pending = asyncio.create_task(self.post('/owner/camera/view', h))
        await self.settle(lambda: self.sign() is not None and self.sign_painted())
        receipt = time.monotonic()
        await asyncio.sleep(0.5)                                        # the sign is painted and acknowledged; the panel is dark
        self.assertEqual((self.backlight()[0], self.connects, self.panel_lit(), pending.done()), ('4', [], False, False))
        self.assertTrue(self.indicator.lit(True), 'the policy record says awake all along: that is only its intent')
        self.assertGreater(len(self.failed_writes), 3, 'the dimmer keeps retrying')
        self.fail_until = 0                                             # the write goes through on the next poll
        await self.settle(lambda: self.panel_lit())
        light = time.monotonic()
        status, value = await pending
        self.assertEqual(status, 200, value)
        self.assertEqual((self.connects, seen), ([True], {'files': ('0', '100'), 'lit': True}))
        self.assertGreaterEqual(time.monotonic() - light, 0.3 - 0.12, 'the settle did not count from the light')
        self.assertGreaterEqual(light - receipt, 0.5)
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % value['view'], h))[0], 200)
        await self.asleep_again()

    async def test_a_panel_that_never_powers_on_refuses_and_forged_claims_do_not_count(self):
        self.tune(CARD_WAIT_S=0.6)
        self.write_fails = lambda name: name == 'bl_power'                # the panel is off already: only the wake needs this write
        self.forge = True                                               # the UI user's record claims applied light too
        h = await self.login()
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'display_asleep'}))
        self.assertTrue(self.failed_writes)
        self.assertIs(self.record()['backlight']['lit'], True)          # the forged claim was there, and was not read
        self.assertEqual((self.connects, self.sign(), self.feed.exists(), self.backlight()[0]), ([], None, False, '4'))
        self.assertEqual(self.audits('camera.view.end'), ['display_asleep'])
        self.write_fails = lambda name: False
        await self.asleep_again()
        # Brightness that will not rise is the same: power on, level 0.
        self.write_fails = lambda name: name == 'brightness'
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'display_asleep'}))
        self.assertEqual(self.connects, [])
        self.write_fails = lambda name: False
        await self.asleep_again()

    async def test_power_lost_during_a_view_ends_it(self):
        for what in ('bl_power', 'brightness'):
            with self.subTest(what):
                self.control.buckets.pop('camera-view', None)
                h, view, r = await self.held()
                self.assertEqual(await self.read_frame(r), JPEG)
                self.assertEqual((self.backlight(), self.panel_lit()), (('0', '100'), True))
                self.write_fails = lambda name: name == what            # something else darkens the panel, and the dimmer cannot undo it
                (self.bl / what).write_text('4' if what == 'bl_power' else '0')
                await self.ended('display_asleep', r)
                self.assertEqual(await self.post('/owner/camera/view/%s/renew' % view, h), (404, {'error': 'camera_view_gone', 'reason': 'display_asleep'}))
                self.write_fails = lambda name: False
                await self.asleep_again()
                for row in list(self.control.tokens.db.execute('SELECT seq FROM audit WHERE event=?', ('camera.view.end',))):
                    self.control.tokens.db.execute('DELETE FROM audit WHERE seq=?', row)

    async def test_a_power_file_that_cannot_be_read_or_is_gone_is_not_light(self):
        """Start: bl_power cannot be examined (EIO) while the real file still says 4, and brightness
        rises: refused. Mid-view: the power file disappears: the view ends."""
        self.tune(CARD_WAIT_S=0.8)
        h = await self.login()
        power, real, errors = self.bl / 'bl_power', os.lstat, []

        def lstat(path, *args, **kwargs):
            if str(path) == str(power):
                errors.append(1)
                raise OSError(errno.EIO, 'mock power metadata I/O error')
            return real(path, *args, **kwargs)
        with mock.patch.object(os, 'lstat', lstat):
            self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'display_asleep'}))
            self.assertEqual(json.loads(self.evidence.read_bytes())['power'], 'unknown')
        self.assertTrue(errors)
        self.assertEqual(self.connects, [])
        await self.asleep_again()
        self.tune(CARD_WAIT_S=8)
        self.control.buckets.pop('camera-view', None)
        h, view, r = await self.held()
        self.assertEqual(await self.read_frame(r), JPEG)
        power.unlink()
        await self.ended('display_asleep', r)
        record = json.loads(self.evidence.read_bytes())
        self.assertEqual((record['power'], record['lit']), ('absent', False))
        power.write_text('4')
        await self.asleep_again()

    async def test_stale_evidence_ends_a_view_and_refuses_the_next(self):
        """The root dimmer stops with its last record (lit) left behind: 3 s after its stamp the
        record is no evidence, whatever the UI-state record goes on saying."""
        h, view, r = await self.held()
        last = json.loads(self.evidence.read_bytes())
        self.assertIs(last['lit'], True)
        await self.stop_root_dimmer()
        raw = self.evidence.read_bytes()
        began = self.control.clock()
        await self.settle(lambda: self.audits('camera.view.end') != [], 'a stale record kept the view')
        self.assertEqual(self.audits('camera.view.end'), ['display_asleep'])
        self.assertGreaterEqual(self.control.clock() - json.loads(raw)['mono_ms'] / 1000, 3.0)
        self.assertLess(self.control.clock() - began, 4.0)
        self.assertEqual(self.evidence.read_bytes(), raw)
        await self.all_dark()
        self.tune(CARD_WAIT_S=0.4)
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'display_asleep'}))
        self.assertEqual(len(self.connects), 1)
        self.evidence.unlink()                                          # no record at all
        self.control.buckets.pop('camera-view', None)
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'display_asleep'}))
        self.assertEqual(len(self.connects), 1)
        self.evidence.write_bytes(raw)

    async def test_no_helper_before_the_receipt_of_a_lit_screen(self):
        """The order in Sleep hours: feed, sign published, UI state awake, receipt, and only then the helper."""
        order = []
        write = self.C.FEED.AtomicFeed.write

        def feed_written(feed, value):
            if feed.path == self.feed and 'feed' not in order:
                order.append('feed')
            return write(feed, value)
        ack = self.indicator.acknowledge

        def acknowledged(*args, **kwargs):
            card = args[4] if len(args) > 4 else kwargs.get('card')
            if card and card['publisher'] == 'platform_camera' and 'receipt' not in order:
                order.extend((['lit'] if self.record()['awake'] else ['dark']) + ['receipt'])
            return ack(*args, **kwargs)

        async def connecting():
            order.append('helper')
        self.on_connect = connecting
        h = await self.login()
        with mock.patch.object(self.C.FEED.AtomicFeed, 'write', autospec=True, side_effect=feed_written), mock.patch.object(self.indicator, 'acknowledge', acknowledged):
            status, value = await self.post('/owner/camera/view', h)
        self.assertEqual(status, 200)
        self.assertEqual(order, ['feed', 'lit', 'receipt', 'helper'])
        self.assertEqual(self.connects, [True])
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % value['view'], h))[0], 200)
        await self.asleep_again()

    async def test_a_screen_that_cannot_be_shown_awake_refuses_and_nothing_stays_lit(self):
        self.tune(CARD_WAIT_S=0.4)
        h = await self.login()
        for name, error in (('bridge', 'display_asleep'), ('kiosk', 'camera_sign_not_visible')):
            with self.subTest(name):
                self.bridge_runs, self.kiosk_runs = name != 'bridge', name != 'kiosk'
                if name == 'kiosk':
                    await self.settle(lambda: self.record()['awake'] is False)
                pending = asyncio.create_task(self.post('/owner/camera/view', h))
                await self.settle(lambda: self.sign() is not None)
                self.assertEqual(self.dimmer()['mode'], 'full', 'the policy does light the screen while control waits')
                self.assertEqual(await pending, (409, {'error': error}))
                self.assertEqual((self.connects, self.sign(), self.feed.exists(), self.control.camera_view['state']['view']), ([], None, False, None))
                got = self.dimmer()
                self.assertEqual((got['mode'], got['ownerWake']), ('off', None), 'nothing stays lit after the refusal')
                self.bridge_runs = self.kiosk_runs = True
        self.assertEqual(self.audits('camera.view.end'), ['display_asleep', 'camera_sign_not_visible'])
        await self.asleep_again()

    async def test_every_end_path_lets_sleep_resume(self):
        h = await self.login()

        async def privacy_block():
            self.allowed = False

        async def logout():
            self.assertEqual((await self.post('/owner/logout', h))[0], 200)

        async def kiosk_dies():
            self.kiosk_runs = False

        async def bridge_dies():
            self.bridge_runs = False

        async def agent_card():
            await self.agent_card()

        async def shutdown():
            self.control.camera_view['end_current']('shutdown')
        ends = (('stopped', None), ('lease_lapsed', 'wait'), ('privacy_camera_blocked', privacy_block), ('camera_sign_not_visible', kiosk_dies),
                ('camera_sign_not_visible', agent_card), ('display_asleep', bridge_dies), ('shutdown', shutdown), ('session_ended', logout))
        for n, (reason, cause) in enumerate(ends):
            with self.subTest(reason=reason, cause=getattr(cause, '__name__', cause)):
                self.allowed = self.kiosk_runs = self.bridge_runs = True
                await self.settle(lambda: self.sign() is None and not any(r['message']['placement'] != 'toast' for r in self.control.messages.values()))
                self.control.buckets.pop('camera-view', None)            # eight starts: the six-a-minute limit is not the subject
                # Shortened for the one step that waits for it: the lease; the age at which a UI record stops being evidence.
                with mock.patch.object(self.C, 'LEASE_S', 0.3 if cause == 'wait' else 6), \
                        mock.patch.object(R.INDICATOR, 'UI_OBS_MAX_MS', 1000 if cause is bridge_dies else 5000):
                    status, value = await self.post('/owner/camera/view', h)
                    self.assertEqual(status, 200, value)
                    self.assertEqual(self.dimmer()['ownerWake'], 'camera-view')
                    if cause is None:
                        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % value['view'], h))[0], 200)
                    elif cause != 'wait':
                        await cause()
                    await self.settle(lambda: len(self.audits('camera.view.end')) == n + 1, 'the view did not end: ' + reason)
                self.assertEqual(self.audits('camera.view.end')[-1], reason)
                self.allowed = self.kiosk_runs = self.bridge_runs = True
                for key in [k for k in self.control.messages if k[0] != 'platform_camera']:   # the agent's own card is not the subject here
                    del self.control.messages[key]
                await self.asleep_again()
        self.assertEqual(self.hangups, len(self.connects))

    async def test_control_gone_with_the_feed_left_behind_sleeps_again_within_the_feed_freshness(self):
        h = await self.login()
        status, value = await self.post('/owner/camera/view', h)
        self.assertEqual(status, 200)
        raw = self.feed.read_bytes()
        stamp = json.loads(raw)['mono_ms']
        for task in asyncio.all_tasks():                               # control's writer stops without cleaning up
            if task.get_coro().__name__ == 'feed_loop':
                task.cancel()
        await asyncio.sleep(0.1)
        self.feed.write_bytes(raw)                                     # the last frame is left on the tmpfs
        os.chmod(self.feed, 0o644)
        seam = dict(trust_root=str(self.root), owners=frozenset({os.getuid()}), boot_id=BOOT)
        cfg = {'CAMERA_VIEW_FILE': str(self.feed)}
        fresh = load('dim_night_reader', ROOT / 'services/lumenos-dim/lumenos-dim.py')
        at = lambda ms: fresh.camera_view_decision(cfg, (stamp + ms) / 1000, tracker=fresh.FaceSleepTracker(), **seam)
        self.assertEqual((at(3000), at(3001), at(600000)), ({'view': True, 'status': 'fresh'}, {'view': False, 'status': 'stale'}, {'view': False, 'status': 'stale'}))
        self.feed.unlink()
        self.control.camera_view['end_current']('shutdown')

    async def test_cards_apps_and_presence_do_not_wake_a_sleeping_screen(self):
        """No view is running: an agent card, a toast, motion and the strict receipt leave Sleep as it is."""
        await self.agent_card()
        before = len(self.lit)
        await self.settle(lambda: len(self.lit) >= before + 8)
        self.assertEqual(set(self.lit), {(False, 'off')}, 'something lit the screen in Sleep hours')
        self.assertFalse(self.feed.exists())
        key = next(k for k in self.control.messages)
        row = self.control.messages[key]
        self.assertFalse(self.indicator.card_visible(key[0], key[1], row['revision'], self.control.generation))
        self.assertFalse(self.indicator.card_visible(key[0], key[1], row['revision'], self.control.generation, owner_wake=True))
        self.assertEqual((self.indicator.awake(), self.indicator.lit(True)), (False, False))
        got = self.dimmer()
        self.assertEqual((got['mode'], got['ownerWake'], got['status']), ('off', None, 'fresh'))

    async def test_privacy_block_refuses_at_once_in_sleep_hours_and_lights_nothing(self):
        self.allowed = False
        h = await self.login()
        before = len(self.lit)
        loop = asyncio.get_running_loop()
        began = loop.time()
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'privacy_camera_blocked'}))
        self.assertLess(loop.time() - began, 0.5)
        await self.settle(lambda: len(self.lit) >= before + 5)
        self.assertEqual(set(self.lit), {(False, 'off')})
        self.assertEqual((self.connects, self.sign(), self.feed.exists()), ([], None, False))
        self.assertEqual((self.audits('camera.view.start'), self.audits('camera.view.end')), ([], []))

    async def test_the_one_wake_decision_refuses_before_anything_is_lit(self):
        """owner_wake_refusal is where "may an owner view wake the screen now" is decided. A refusal
        there (a later do-not-disturb) is answered with its own code before feed, sign or helper."""
        decide = self.control.camera_view['decide']
        self.assertEqual(set(decide), {'owner_wake_refusal'})
        self.assertIsNone(await decide['owner_wake_refusal']())         # today: yes...
        self.allowed = False
        self.assertEqual(await decide['owner_wake_refusal'](), 'privacy_camera_blocked')   # ...unless the camera is blocked
        self.allowed = True
        real, asked = decide['owner_wake_refusal'], []

        async def refuse():
            asked.append(self.feed.exists() or self.sign() is not None)
            return 'camera_unavailable'
        decide['owner_wake_refusal'] = refuse
        h = await self.login()
        before = len(self.lit)
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_unavailable'}))
        self.assertEqual(asked, [False])
        await self.settle(lambda: len(self.lit) >= before + 5)
        self.assertEqual(set(self.lit), {(False, 'off')})
        self.assertEqual((self.connects, self.sign(), self.feed.exists(), self.audits('camera.view.start')), ([], None, False, []))
        decide['owner_wake_refusal'] = real
        status, value = await self.post('/owner/camera/view', h)
        self.assertEqual(status, 200)
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % value['view'], h))[0], 200)
        await self.asleep_again()

    async def test_owner_state_says_when_the_screen_is_in_its_sleep_hours(self):
        """display_sleep_hours: what the Look in page reads to say beforehand that looking in wakes the screen."""
        h = await self.login()

        async def says():
            value = await (await self.client.get('/owner/state', headers=h)).json()
            return value['display_sleep_hours'], value['display_awake']
        self.assertEqual(await says(), (True, False))
        status, view = await self.post('/owner/camera/view', h)          # a view does not change the answer: still Sleep hours
        self.assertEqual(status, 200)
        self.assertEqual(await says(), (True, False))
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % view['view'], h))[0], 200)
        await self.asleep_again()
        self.sleeping = False
        await self.settle(lambda: self.indicator.awake())
        self.assertEqual(await says(), (False, True))
        self.sleeping = True
        await self.settle(lambda: self.control.face_sleep.sleeping())
        self.policy.cancel()                                            # the publisher stops: unknown is not "asleep"
        last = self.control.face_sleep.last
        with mock.patch.object(self.control, 'clock', lambda: last['mono_ms'] / 1000 + 3.001):
            self.assertIs(self.control.face_sleep.sleeping(), False)
        self.control.face_sleep.last = None
        self.assertEqual((await says())[0], False)

    async def test_sleep_hours_that_begin_or_end_during_a_view_do_not_interrupt_it(self):
        self.sleeping = False
        await self.settle(lambda: self.indicator.awake())
        h, view, r = await self.held()
        self.sleeping = True                                            # the window opens mid-view
        await self.settle(lambda: self.record()['faceSleep'].get('ownerWake') == 'camera-view' and not self.indicator.awake())
        self.assertIs(self.indicator.lit(True), True)
        await asyncio.sleep(0.3)
        self.assertEqual(self.audits('camera.view.end'), [])
        self.assertEqual(await self.read_frame(r), JPEG)
        self.sleeping = False                                           # and closes again
        await self.settle(lambda: self.indicator.awake())
        await asyncio.sleep(0.3)
        self.assertEqual(self.audits('camera.view.end'), [])
        self.sleeping = True
        await self.settle(lambda: self.record()['faceSleep'].get('ownerWake') == 'camera-view')
        self.assertEqual((await self.post('/owner/camera/view/%s/stop' % view, h))[0], 200)
        await self.ended('stopped', r)
        await self.asleep_again()


class NoFrameWithoutTheSign(Case):
    """The headline rule with the custody poll out of the picture: the check made immediately
    before each frame is written is what keeps a frame from leaving without the sign."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tune(CUSTODY_POLL_S=600)

    async def frames_until_the_end(self, r):
        frames = []
        async def read():
            while True:
                frame = await self.read_frame(r)
                if frame is None:
                    return
                frames.append(frame)
        await asyncio.wait_for(read(), 5)
        return frames

    async def test_a_receipt_gone_stale_before_the_stream_is_opened_sends_no_frame(self):
        with mock.patch.object(R.INDICATOR, 'ACK_FRESH_S', 0.2):
            h = await self.login()
            status, value = await self.post('/owner/camera/view', h)
            self.assertEqual(status, 200, value)
            self.renderer_paints = False
            await self.settle(lambda: not self.sign_on_glass())
            r = await self.client.get('/owner/camera/view/%s/stream' % value['view'], headers=h)
            body = await asyncio.wait_for(r.read(), 5)
        self.assertNotIn(b'\xff\xd8', body)
        await self.ended('camera_sign_not_visible')

    async def test_a_receipt_gone_stale_mid_stream_stops_the_frames(self):
        with mock.patch.object(R.INDICATOR, 'ACK_FRESH_S', 0.2):
            h, view, r = await self.held()
            self.assertEqual(await self.read_frame(r), JPEG)
            self.renderer.cancel()   # the renderer goes silent
            await self.settle(lambda: not self.sign_on_glass())
            self.frame = LATE        # every frame the helper makes from here on comes after the loss
            frames = await self.frames_until_the_end(r)
        self.assertNotIn(LATE, frames)
        await self.ended('camera_sign_not_visible')

    async def test_a_receipt_for_another_revision_mid_stream_stops_the_frames(self):
        h, view, r = await self.held()
        self.assertEqual(await self.read_frame(r), JPEG)
        self.renderer.cancel()
        row = self.sign()
        self.indicator.acknowledge(0, 0, 'cleared', 'cleared', {'publisher': 'platform_camera', 'id': 'viewing', 'revision': row['revision'] + 1,
                                                                 'generation': self.control.generation, 'state': 'shown'})
        self.assertFalse(self.sign_on_glass())
        self.frame = LATE
        frames = await self.frames_until_the_end(r)
        self.assertNotIn(LATE, frames)
        await self.ended('camera_sign_not_visible')

    async def test_the_display_no_longer_awake_mid_stream_stops_the_frames(self):
        h, view, r = await self.held()
        self.assertEqual(await self.read_frame(r), JPEG)
        self.awake, self.frame = False, LATE
        self.assertNotIn(LATE, await self.frames_until_the_end(r))
        await self.ended('display_asleep')

    async def test_a_receipt_lapsing_while_the_helper_is_awaited_refuses_the_view(self):
        async def lapse():
            self.renderer_paints = False
            await self.settle(lambda: not self.sign_on_glass())
        self.on_connect = lapse
        with mock.patch.object(R.INDICATOR, 'ACK_FRESH_S', 0.2):
            h = await self.login()
            self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_sign_not_visible'}))
        self.assertEqual((self.connects, self.control.camera_view['state']['view']), ([True], None))
        await self.settle(lambda: self.hangups == 1, 'the helper was left connected')
        self.assertEqual(self.audits('camera.view.end'), ['camera_sign_not_visible'])
        self.lingers()

    async def test_the_sign_replaced_or_dismissed_ends_the_view_without_waiting_for_a_poll(self):
        key = self.control.create_key(self.control.owner_principal, 'agent', ['cards:write'], None)
        agent = {'Host': 'mirror.test:8443', 'Authorization': 'Bearer ' + key['key']}
        card = {'schema': 1, 'id': 'other', 'type': 'text', 'title': 'Hello', 'content': {'body': 'x'}}
        h = await self.login()
        for n, replace in enumerate(('card', 'dismiss', 'toast')):
            self.control.buckets.clear()
            self.control.tokens.db.execute("DELETE FROM audit WHERE event='camera.view.end'")
            status, value = await self.post('/owner/camera/view', h)   # no stream: only custody could end it
            self.assertEqual(status, 200, value)
            if replace == 'card':
                self.assertEqual((await self.client.post('/v1/show', json=card, headers={**agent, 'Idempotency-Key': 'k%d' % n})).status, 201)
            elif replace == 'dismiss':
                self.control.dismiss(self.control.kiosk_principal, 'platform_camera', 'viewing', self.sign()['revision'])
            else:   # a toast does not take the sign's place: the view goes on
                toast = {'schema': 1, 'id': 'note', 'type': 'notify', 'content': {'text': 'Hello'}}
                self.assertEqual((await self.client.post('/v1/notify', json=toast, headers={**agent, 'Idempotency-Key': 'k%d' % n})).status, 201)
                await asyncio.sleep(0.2)
                self.assertEqual(self.audits('camera.view.end'), [])
                self.assertEqual((await self.post('/owner/camera/view/%s/stop' % value['view'], h))[0], 200)
                break
            await self.ended('camera_sign_not_visible')
            self.assertEqual((await self.post('/owner/camera/view/%s/renew' % value['view'], h)),
                             (404, {'error': 'camera_view_gone', 'reason': 'camera_sign_not_visible'}))


class Ending(Case):
    async def test_a_wake_feed_that_cannot_be_cleared_does_not_keep_the_view_held(self):
        self.tune(CARD_LINGER_S=0.3)
        h, view, r = await self.held()
        camera = self.control.camera_view['state']
        with mock.patch.object(self.C.FEED.AtomicFeed, 'clear', side_effect=RuntimeError('no')):
            self.assertEqual(await self.post('/owner/camera/view/%s/stop' % view, h), (200, {'stopped': True}))
            self.assertIsNone(camera['view'])
            await asyncio.wait_for(self.drained(r), 5)   # the waiting stream was woken
            await self.settle(lambda: camera['feed'] is None)   # the lingering feed stopped although clear raised
            self.awake = False
            self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'display_asleep'}))   # clear raises inside end()
            self.assertIsNone(camera['view'])
            self.awake = True
            status, value = await self.post('/owner/camera/view', h)
            self.assertEqual(status, 200, value)
            self.assertEqual(await self.post('/owner/camera/view/%s/stop' % value['view'], h), (200, {'stopped': True}))
        await self.all_dark()

    async def test_an_end_while_the_helper_is_being_connected_hangs_up_on_it(self):
        async def end_now():
            camera = self.control.camera_view
            camera['end'](camera['state']['view'], 'shutdown')   # what shutdown, or a Privacy block, does
        self.on_connect = end_now
        h = await self.login()
        self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_unavailable'}))
        self.assertEqual(len(self.connects), 1)
        await self.settle(lambda: self.hangups == 1, 'the helper was left connected after the view had ended')
        self.assertEqual(self.audits('camera.view.end'), ['shutdown'])
        self.lingers()


class PrivacyGate(Case):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tune(PRIVACY_POLL_S=600)   # only the owner's Privacy route can end the view here

    async def test_blocking_the_camera_in_privacy_ends_the_view_at_once(self):
        h, view, r = await self.held()
        self.assertEqual((await self.post('/owner/privacy/microphone', h, {'allowed': False}))[0], 200)
        self.assertEqual((await self.post('/owner/privacy/camera', h, {'allowed': True, 'password': 'right'}))[0], 200)
        self.assertEqual(self.audits('camera.view.end'), [])
        self.assertEqual(await self.read_frame(r), JPEG)
        self.assertEqual((await self.post('/owner/privacy/camera', h, {'allowed': False}))[0], 200)
        self.assertEqual(self.audits('camera.view.end'), ['privacy_camera_blocked'])
        await self.ended('privacy_camera_blocked', r)
        self.assertEqual(await self.post('/owner/camera/view/%s/renew' % view, h), (404, {'error': 'camera_view_gone', 'reason': 'privacy_camera_blocked'}))

    async def test_a_block_the_privacy_helper_did_not_answer_still_ends_the_view(self):
        h, view, r = await self.held()
        self.privacy_client.fail = OSError('gone')
        self.assertEqual(await self.post('/owner/privacy/camera', h, {'allowed': False}), (503, {'error': 'privacy_unavailable'}))
        await self.ended('camera_unavailable', r)   # ended, and not called a block: the gate's state is not known

    async def test_a_block_while_the_view_is_starting_refuses_it(self):
        self.renderer_paints = False
        h = await self.login()
        pending = asyncio.create_task(self.post('/owner/camera/view', h))
        await self.settle(lambda: self.sign() is not None)
        self.assertEqual((await self.post('/owner/privacy/camera', h, {'allowed': False}))[0], 200)
        self.renderer_paints = True
        self.assertEqual(await pending, (409, {'error': 'privacy_camera_blocked'}))
        self.assertEqual((self.connects, self.sign(), self.feed.exists()), ([], None, False))

    async def test_a_helper_that_ends_because_of_a_block_is_reported_as_the_block(self):
        h, view, r = await self.held()
        self.assertEqual(await self.read_frame(r), JPEG)
        asked = self.asked
        self.allowed = False       # the camera helper reads the gate itself and ends: control sees only the hang-up
        self.helper.close()
        self.close_helper_clients()
        await self.ended('privacy_camera_blocked', r)
        self.assertEqual(self.asked, asked + 1, 'asked once')
        self.assertEqual(await self.post('/owner/camera/view/%s/renew' % view, h), (404, {'error': 'camera_view_gone', 'reason': 'privacy_camera_blocked'}))

    async def test_a_helper_that_ends_with_privacy_unanswered_is_unavailable(self):
        self.tune(HELPER_END_ASK_S=0.2)
        h, view, r = await self.held()
        self.allowed, self.privacy_delay = False, 30   # the answer would be a block, but it does not come
        self.helper.close()
        self.close_helper_clients()
        await self.ended('camera_unavailable', r)

    async def test_no_answer_from_the_privacy_helper_is_unavailable_not_blocked(self):
        h = await self.login()
        for answer in (None, 1, 'yes', OSError('gone'), asyncio.TimeoutError()):
            self.control.buckets.clear()
            self.allowed = answer
            self.assertEqual(await self.post('/owner/camera/view', h), (409, {'error': 'camera_unavailable'}), answer)
            self.assertEqual((self.connects, self.sign(), self.feed.exists(), self.audits('camera.view.start')), ([], None, False, []))
        self.allowed = True
        self.tune(PRIVACY_POLL_S=0.05)
        h, view, r = await self.held()
        self.allowed = OSError('gone')
        await self.ended('camera_unavailable', r)

    async def test_the_backstop_poll_is_slow_and_the_helper_is_not_asked_every_few_seconds(self):
        self.assertEqual(sys.modules['lumenos_camera_view'].PRIVACY_POLL_S, 600)
        self.assertEqual(load('camera_view_defaults', BASE / 'camera_view.py').PRIVACY_POLL_S, 15)


class Renew(Case):
    async def test_renew_does_not_ask_the_pam_helper_each_time(self):
        h, view, r = await self.held()
        asked = self.control.auth.checks
        for _ in range(5):
            self.assertEqual(await self.post('/owner/camera/view/%s/renew' % view, h), (200, {'lease_s': 6}))
        self.assertEqual(self.control.auth.checks, asked)
        self.tune(AUTH_CHECK_S=0)
        for _ in range(2):
            self.assertEqual(await self.post('/owner/camera/view/%s/renew' % view, h), (200, {'lease_s': 6}))
        self.assertEqual(self.control.auth.checks, asked + 2)
        self.assertEqual(await self.post('/owner/camera/view/%s/stop' % view, h), (200, {'stopped': True}))

    async def test_a_changed_password_ends_the_view_within_the_lease(self):
        self.assertLessEqual(self.C.AUTH_CHECK_S, self.C.LEASE_S)
        self.tune(AUTH_CHECK_S=0.5)
        h, view, r = await self.held()
        self.control.auth.epoch = 'epoch2'   # the password was changed
        loop = asyncio.get_running_loop()
        began, replies = loop.time(), []
        while not replies or replies[-1][0] == 200:
            await asyncio.sleep(0.1)
            replies.append(await self.post('/owner/camera/view/%s/renew' % view, h))
        self.assertEqual(replies[-1], (401, {'error': 'owner_session_expired'}))
        await self.ended('session_ended', r)
        self.assertLess(loop.time() - began, 3)

    async def test_a_last_lightweight_renew_then_silence_cannot_outlive_the_account_deadline(self):
        # A renew younger than the full-check age extends the lease with no account check; the
        # deadline counts from the last full check and does not move.
        self.tune(AUTH_CHECK_S=0.4, AUTH_MAX_AGE_S=0.8, LEASE_S=5)
        h, view, r = await self.held()
        state = self.control.camera_view['state']['view']
        anchored, asked = state['auth_at'], self.control.auth.checks
        self.control.auth.epoch = 'epoch2'   # the password was changed
        self.assertLess(self.control.clock() - anchored, 0.4)
        self.assertEqual((await self.post('/owner/camera/view/%s/renew' % view, h))[0], 200)
        self.assertEqual(self.control.auth.checks, asked)   # lightweight: nobody was asked
        await self.ended('lease_lapsed', r)
        self.assertLess(self.control.clock() - anchored, 0.8 + 0.3)

    async def test_the_account_deadline_counts_from_before_a_slow_check(self):
        self.tune(AUTH_CHECK_S=0.2, AUTH_MAX_AGE_S=0.8, LEASE_S=5)
        h, view, r = await self.held()
        state = self.control.camera_view['state']['view']
        await asyncio.sleep(0.25)
        before = self.control.clock()
        self.assertEqual((await self.post('/owner/camera/view/%s/renew' % view, h))[0], 200)
        self.assertLessEqual(state['auth_at'], before + 0.05)
        self.assertGreaterEqual(state['auth_at'], before - 0.05)
        await self.ended('lease_lapsed', r)  # no further renew: the deadline alone ends it

    async def test_the_account_is_checked_again_before_the_camera_when_the_sign_was_slow(self):
        self.tune(AUTH_CHECK_S=0.0)
        asked = self.control.auth.checks
        h, view, r = await self.held()
        self.assertGreaterEqual(self.control.auth.checks - asked, 2)   # at start and before the camera
        self.assertEqual(await self.post('/owner/camera/view/%s/stop' % view, h), (200, {'stopped': True}))

    async def test_the_account_deadline_fits_the_pages_cadence(self):
        self.assertLessEqual(self.C.AUTH_MAX_AGE_S, self.C.LEASE_S)
        self.assertLessEqual(self.C.AUTH_CHECK_S + 2 * 2, self.C.AUTH_MAX_AGE_S)   # two renews may be lost
        self.tune(AUTH_CHECK_S=0.15, AUTH_MAX_AGE_S=0.6, LEASE_S=0.6)
        h, view, r = await self.held()
        for _ in range(12):                  # the page's 2 s renew, scaled to 0.2 s
            await asyncio.sleep(0.2)
            self.assertEqual((await self.post('/owner/camera/view/%s/renew' % view, h))[0], 200)
        self.assertEqual(await self.post('/owner/camera/view/%s/stop' % view, h), (200, {'stopped': True}))

    async def test_a_changed_password_seen_by_any_owner_request_ends_the_view(self):
        h, view, r = await self.held()
        self.control.auth.epoch = 'epoch2'
        state = await self.client.get('/owner/state', headers=h)
        self.assertEqual(state.status, 401)
        await self.ended('session_ended', r)

    async def test_renew_still_needs_the_session_csrf_and_origin(self):
        h, view, r = await self.held()
        for bad in ({k: v for k, v in h.items() if k != 'X-CSRF-Token'}, {**h, 'Origin': 'https://evil.test'}):
            self.assertEqual(await self.post('/owner/camera/view/%s/renew' % view, bad), (403, {'error': 'csrf_required'}))
        self.assertEqual((await self.post('/owner/camera/view/%s/renew' % view, {**h, 'Cookie': '__Host-lumenos=' + 'x' * 43}))[0], 401)
        self.assertEqual(await self.post('/owner/camera/view/%s/stop' % view, h), (200, {'stopped': True}))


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
            # Nor is there a seam for the applied light here: production builds the reader of the
            # root dimmer's record itself (indicator.PanelState, root-owned file only).
            panel = {'lit': True, 'made': []}

            def panel_state(*args, **kwargs):
                panel['made'].append((args, sorted(kwargs)))
                return lambda: panel['lit']
            with mock.patch.object(R.INDICATOR, 'PanelState', panel_state):
                app = R.create_app(control, origin='https://mirror.test:8443', networks=['127.0.0.0/8'], privacy_client=privacy,
                                   camera_view={'connect': connect, 'feed_path': Path(folder) / 'feed/camera-view.json', 'trust_root': Path(folder)})
            self.assertEqual(panel['made'], [((), ['clock'])], 'the default record, owner root: no path or owner override')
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
                        # allowed: it goes on to the sign, which nobody paints here. Refused as "blocked"
                        # only on a clear block; no answer or an odd one is refused as unavailable.
                        clear = isinstance(reply, dict) and reply.get('camera', {}).get('allowed') is False
                        error = 'camera_sign_not_visible' if not blocked else 'privacy_camera_blocked' if clear else 'camera_unavailable'
                        self.assertEqual((r.status, (await r.json())['error']), (409, error), reply)
                        self.assertEqual(('platform_camera', 'viewing') in control.revisions, not blocked)
                    control.buckets.clear()
                    panel['lit'] = False   # awake by the policy record, the root dimmer's record does not say lit
                    r = await client.post('/owner/camera/view', json={}, headers=h)
                    self.assertEqual((r.status, (await r.json())['error']), (409, 'display_asleep'))
                self.assertEqual((privacy.calls, connects), ([{'op': 'status'}] * 7, []))
            finally:
                await client.close()
                control.close()


class WakeFeed(Case):
    def read(self):
        raw = self.feed.read_bytes()
        return raw, json.loads(raw)

    async def test_exact_fields_and_the_dimmers_own_reader_accepts_two_views_in_a_row(self):
        self.tune(CARD_LINGER_S=0.4)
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
            self.assertEqual(decide(), {'view': True, 'status': 'fresh'}, 'the screen stays lit while the sign lingers')
            await self.all_dark()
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
