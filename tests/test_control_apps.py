"""Apps v1: package admission, media admission, the signed store index, grants, revoke,
the media registry, audit-before-action, the root helper's request shape and the owner routes.
Temp directories and throwaway ssh keys only; no network, no systemd, no device."""
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
ASSETS = ROOT / 'services/lumenos-media/assets'
sys.path.insert(0, str(BASE))
import runtime as R  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


A = load('lumenos_apps_store', BASE / 'apps_store.py')
sys.modules['lumenos_apps_store'] = A
P = A.P
M = P.M
H = load('apps_helper_under_test', BASE / 'apps-helper.py')
WAV = (ASSETS / 'chime.wav').read_bytes()
MP4 = (ASSETS / 'demo-video.mp4').read_bytes()
POSTER = b'RIFF' + (len(b'WEBPVP8 ' + bytes(20)) ).to_bytes(4, 'little') + b'WEBPVP8 ' + bytes(20)
URL = 'https://github.com/ril3y/lumenos/releases/download/'


def keygen(folder, name):
    path = Path(folder) / name
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', name, '-f', str(path)], check=True)
    return path, ' '.join(path.with_suffix('.pub').read_text().split()[:2])


def sign(key, data, namespace):
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / 'data'
        src.write_bytes(data)
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(src)], check=True, capture_output=True)
        return (Path(tmp) / 'data.sig').read_bytes()


def manifest(**over):
    m = {'schema': 2, 'id': 'boo', 'name': 'Boo', 'description': 'Jump scares.', 'version': '1.0.0', 'revision': 1,
         'publisher': {'id': 'lumenos', 'name': 'LumenOS'}, 'platform_api': {'app_api': [2, 2]}, 'privacy': 'high',
         'capabilities': ['display:card', 'display:stage', 'media:play', 'panel'], 'limits': {'stageMaxS': 15},
         'media': {'bundled': [{'id': 'creak', 'kind': 'audio', 'file': 'media/creak.wav', 'title': 'Creaky door'},
                               {'id': 'face', 'kind': 'video', 'file': 'media/face.mp4', 'title': 'Face', 'poster': 'media/face.webp'}]},
         'panel': 'panel.json'}
    m.update(over)
    return m


PANEL = {'schema': 1, 'tabs': [{'id': 'scares', 'label': 'Scares', 'blocks': [{'type': 'now-playing'}, {'type': 'media-grid', 'media': ['creak', 'face']}]},
                               {'id': 'gallery', 'label': 'Gallery', 'blocks': [{'type': 'gallery'}]}]}


def tar(members, typeflags=None):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w', format=tarfile.USTAR_FORMAT) as t:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(data), 0, 0o644
            if typeflags and name in typeflags:
                info.type, info.size, info.linkname = typeflags[name], 0, 'app.json'
                t.addfile(info)
                continue
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


def package(key, m=None, panel=PANEL, payload=None, namespace='lumenos-app', extra=(), drop=(), listing_over=None, typeflags=None):
    m = manifest() if m is None else m
    files = {'app.json': json.dumps(m).encode()}
    if panel is not None:
        files['panel.json'] = json.dumps(panel).encode()
    files.update(payload if payload is not None else {'media/creak.wav': WAV, 'media/face.mp4': MP4, 'media/face.webp': POSTER})
    listing = {'schema': 1, 'files': {n: {'bytes': len(d), 'sha256': P.sha256(d)} for n, d in files.items()}}
    if listing_over:
        listing_over(listing)
    raw = json.dumps(listing).encode()
    members = [(n, d) for n, d in sorted(files.items()) if n not in drop] + [('files.json', raw), ('files.json.sig', sign(key, raw, namespace))] + list(extra)
    return tar(members, typeflags)


class Keys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pub_key, cls.pub = keygen(cls.tmp.name, 'publisher')
        cls.other_key, cls.other = keygen(cls.tmp.name, 'other')
        cls.store_key, cls.store_pub = keygen(cls.tmp.name, 'store')
        cls.good = package(cls.pub_key)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def refused(self, code, fn, *args, **kwargs):
        with self.assertRaises(P.PackageError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(str(caught.exception), code)


class Media(unittest.TestCase):
    def test_qualified_demo_video_is_admitted_and_stream_copied(self):
        seconds, frames, stream = M.check_mp4(MP4, 15)
        self.assertEqual((seconds, frames), (12.0, 720))
        self.assertTrue(stream.startswith(M.START))
        self.assertIn(M.START + bytes([0x67]), stream)  # avcC SPS precedes the first IDR

    def test_video_longer_than_the_stage_limit_is_refused(self):
        with self.assertRaisesRegex(M.MediaError, 'video_too_long'):
            M.check_mp4(MP4, 10)

    def test_non_qualified_level_in_avcc_is_refused(self):
        at = MP4.index(b'avcC') + 4
        bad = MP4[:at + 3] + bytes([40]) + MP4[at + 4:]
        with self.assertRaisesRegex(M.MediaError, 'video_avcc'):
            M.check_mp4(bad, 15)

    def test_fragmented_or_extra_boxes_are_refused(self):
        with self.assertRaisesRegex(M.MediaError, 'mp4_box_refused:moof'):
            M.check_mp4(MP4 + (16).to_bytes(4, 'big') + b'moof' + bytes(8), 15)

    def test_wav_rules(self):
        self.assertAlmostEqual(M.wav_seconds(WAV), 1.089, places=2)
        for bad in (WAV[:40], b'RIFX' + WAV[4:], WAV[:20] + (24).to_bytes(2, 'little') + WAV[22:], WAV + b'\0\0'):
            with self.assertRaises(M.MediaError):
                M.wav_seconds(bad)

    def test_poster_is_checked_by_magic_only(self):
        self.assertEqual(M.check_poster(POSTER), 'image/webp')
        with self.assertRaises(M.MediaError):
            M.check_poster(b'<svg onload=alert(1)>' + bytes(20))


class Package(Keys):
    def test_good_package_is_admitted(self):
        pkg = P.admit(self.good, self.pub, 'lumenos')
        self.assertEqual(set(pkg['media']), {'creak', 'face'})
        self.assertEqual(pkg['media']['face']['poster_type'], 'image/webp')
        self.assertEqual(pkg['panel'], PANEL)

    def test_signature_rules(self):
        self.refused('signature_invalid', P.admit, self.good, self.other, 'lumenos')
        self.refused('signature_invalid', P.admit, package(self.pub_key, namespace='lumenos-store'), self.pub, 'lumenos')
        self.refused('signature_invalid', P.admit, package(self.other_key), self.pub, 'lumenos')

    def test_member_set_is_exact(self):
        self.refused('package_member_set', P.admit, package(self.pub_key, extra=[('media/extra.wav', WAV)]), self.pub, 'lumenos')
        self.refused('package_member_set', P.admit, package(self.pub_key, drop=('media/creak.wav',)), self.pub, 'lumenos')
        self.refused('package_member_duplicate', P.admit, package(self.pub_key, extra=[('app.json', b'{}')]), self.pub, 'lumenos')
        self.refused('package_member_name', P.admit, package(self.pub_key, extra=[('../evil', b'x')]), self.pub, 'lumenos')
        self.refused('package_member_name', P.admit, package(self.pub_key, extra=[('Media/X', b'x')]), self.pub, 'lumenos')
        self.refused('package_member_not_file', P.admit, package(self.pub_key, extra=[('media/link', b'')], typeflags={'media/link': tarfile.SYMTYPE}), self.pub, 'lumenos')

    def test_listed_digest_must_match(self):
        def tamper(listing):
            listing['files']['media/creak.wav']['sha256'] = '0' * 64
        self.refused('package_file_digest', P.admit, package(self.pub_key, listing_over=tamper), self.pub, 'lumenos')

    def test_manifest_rules(self):
        cases = [('app_capability_unavailable', manifest(capabilities=['camera:record', 'panel'])),
                 ('app_capability_unknown', manifest(capabilities=['root', 'panel'])),
                 ('app_manifest_fields', dict(manifest(), exceptions=['sound-without-card'])),
                 ('app_api_unsupported', manifest(platform_api={'app_api': [1, 2]})),
                 ('package_publisher_mismatch', manifest(publisher={'id': 'someone', 'name': 'X'}))]
        for code, m in cases:
            self.refused(code, P.admit, package(self.pub_key, m=m), self.pub, 'lumenos')

    def test_limits_are_clamped_to_platform_ceilings(self):
        pkg = P.admit(package(self.pub_key, m=manifest(limits={'stageMaxS': 600})), self.pub, 'lumenos')
        self.assertEqual(pkg['manifest']['limits'], {'stageMaxS': 15})

    def test_media_longer_than_granted_stage_is_refused(self):
        self.refused('app_media_refused:face:video_too_long', P.admit, package(self.pub_key, m=manifest(limits={'stageMaxS': 5})), self.pub, 'lumenos')

    def test_panel_rules(self):
        bad = [('app_panel_block_unknown', [{'type': 'iframe'}]), ('app_panel_block_unavailable', [{'type': 'preview'}]),
               ('app_panel_invalid', [{'type': 'media-grid', 'media': ['other-apps-clip']}]),
               ('app_panel_invalid', [{'type': 'gallery', 'url': 'https://x'}])]
        for code, blocks in bad:
            panel = {'schema': 1, 'tabs': [{'id': 'a', 'label': 'A', 'blocks': blocks}]}
            self.refused(code, P.admit, package(self.pub_key, panel=panel), self.pub, 'lumenos')

    def test_index_pins_digest_declaration_and_identity(self):
        entry = index_entry(self.good)
        P.admit(self.good, self.pub, 'lumenos', expect=entry)
        self.refused('package_digest_mismatch', P.admit, self.good, self.pub, 'lumenos', expect=dict(entry, sha256='1' * 64))
        self.refused('package_declaration_mismatch', P.admit, self.good, self.pub, 'lumenos', expect=dict(entry, declaration_sha256='1' * 64))
        self.refused('package_index_mismatch', P.admit, self.good, self.pub, 'lumenos', expect=dict(entry, revision=2))


def index_entry(blob, **over):
    members = P.read_tar(blob)
    m = json.loads(members['app.json'])
    row = {'id': m['id'], 'version': m['version'], 'revision': m['revision'], 'publisher': m['publisher']['id'],
           'url': URL + 'app-%s-%s/%s-%s.lmapp' % (m['id'], m['version'], m['id'], m['version']), 'bytes': len(blob),
           'sha256': P.sha256(blob), 'declaration_sha256': P.sha256(members['app.json']), 'title': m['name'],
           'summary': m['description'], 'capabilities': m['capabilities'], 'limits': m.get('limits', {})}
    row.update(over)
    return row


class Media_:
    """A fake lumenos-media: records requests, plays one thing at a time."""
    def __init__(self):
        self.calls, self.asset = [], None

    def __call__(self, request):
        self.calls.append(request)
        if request['op'] == 'status':
            return {'ok': True, 'asset': self.asset}
        if request['op'] == 'stop':
            self.asset = None
            return {'ok': True}
        if self.asset:
            return {'ok': False, 'error': 'another playback owns the output; stop it first'}
        self.asset = request['asset_id']
        return {'ok': True}


class StoreCase(Keys):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name) / 'apps'
        self.signers = Path(self.dir.name) / 'allowed_signers'
        self.signers.write_text('lumenos-store namespaces="lumenos-store" %s\n' % self.store_pub)
        self.remote, self.media = {}, Media_()
        self.publish(self.good, revision=1)
        self.store = A.Store(root=self.root, signers=self.signers, fetcher=self.fetch, media=self.media)

    def tearDown(self):
        self.dir.cleanup()

    def fetch(self, url, limit):
        data = self.remote[url]
        if len(data) > limit:
            raise P.PackageError('store_download_too_large')
        return data

    def publish(self, blob, revision, key=None, publishers=None, **over):
        entry = index_entry(blob, **over)
        idx = {'schema': 1, 'store': 'lumenos', 'revision': revision, 'publishers': publishers or {'lumenos': self.pub}, 'apps': [entry]}
        raw = json.dumps(idx, sort_keys=True).encode()
        self.remote.update({A.INDEX_URL + 'index.json': raw, A.INDEX_URL + 'index.json.sig': sign(key or self.store_key, raw, 'lumenos-store'),
                            entry['url']: blob})
        return raw


class Store(StoreCase):
    def installed(self):
        self.store.refresh()
        app = self.store.install('boo')
        self.assertEqual(app['status'], 'pending_consent')
        return app

    def test_refresh_needs_the_store_key_and_namespace(self):
        self.publish(self.good, 1, key=self.other_key)
        self.refused('store_signature_invalid', self.store.refresh)
        raw = self.publish(self.good, 1)
        self.remote[A.INDEX_URL + 'index.json.sig'] = sign(self.store_key, raw, 'lumenos-app')
        self.refused('store_signature_invalid', self.store.refresh)

    def test_index_cannot_roll_back_or_change_under_the_same_revision(self):
        self.publish(self.good, 5)
        self.store.refresh()
        self.publish(self.good, 4)
        self.refused('store_index_rollback', self.store.refresh)
        self.publish(self.good, 5, publishers={'lumenos': self.pub, 'extra': self.other})
        self.refused('store_index_conflict', self.store.refresh)
        self.publish(self.good, 6)
        self.assertEqual(self.store.refresh()['revision'], 6)

    def test_publisher_key_comes_from_the_signed_index(self):
        self.publish(self.good, 1, publishers={'lumenos': self.other})
        self.store.refresh()
        self.refused('signature_invalid', self.store.install, 'boo')

    def test_nothing_plays_before_consent_and_consent_must_be_current(self):
        app = self.installed()
        self.assertEqual(json.loads((self.root / 'media.json').read_text() if (self.root / 'media.json').exists() else '{"assets":{}}')['assets'], {})
        self.refused('app_not_granted', self.store.act, 'boo', 'media.play', {'media': 'creak', 'surface': 'audio'}, 'r1')
        self.refused('app_grant_stale', self.store.consent, 'boo', app['grant_revision'] + 1)
        self.store.consent('boo', app['grant_revision'])
        assets = json.loads((self.root / 'media.json').read_text())['assets']
        self.assertEqual(set(assets), {'app_boo_creak', 'app_boo_face'})
        base = self.root / 'installed/boo' / P.sha256(self.good)
        self.assertEqual(assets['app_boo_face'], {'gc520': str(base / 'stream/face.h264'), 'fallback': str(base / 'media/face.mp4')})
        self.assertEqual((base / 'stream/face.h264').read_bytes(), M.check_mp4(MP4, 15)[2])

    def test_play_stop_and_revoke(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        ok = self.store.act('boo', 'media.play', {'media': 'face', 'surface': 'stage'}, 'r1')
        self.assertEqual((ok['surface'], ok['ttl_s']), ('stage', 14))
        self.assertEqual(self.media.asset, 'app_boo_face')
        self.assertEqual(self.store.status()['installs'][0]['playing'], {'media': 'face', 'surface': 'stage', 'title': 'Face'})
        self.refused('media_busy', self.store.act, 'boo', 'media.play', {'media': 'creak', 'surface': 'audio'}, 'r2')
        self.store.revoke('boo')
        self.assertIsNone(self.media.asset)
        self.assertEqual(json.loads((self.root / 'media.json').read_text())['assets'], {})
        self.refused('app_not_granted', self.store.act, 'boo', 'media.play', {'media': 'creak', 'surface': 'audio'}, 'r3')

    def test_args_are_closed_and_scoped_to_the_app(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        for args, code in (({'media': 'app_other_clip', 'surface': 'audio'}, 'app_media_unknown'),
                           ({'media': 'face', 'surface': 'audio'}, 'app_surface_invalid'),
                           ({'media': 'creak', 'surface': 'audio', 'path': '/etc/shadow'}, 'app_args_invalid')):
            self.refused(code, self.store.act, 'boo', 'media.play', args, 'r')
        self.refused('app_not_installed', self.store.act, 'other', 'media.play', {'media': 'creak', 'surface': 'audio'}, 'r')
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start'], [])

    def test_stage_needs_display_stage(self):
        blob = package(self.pub_key, m=manifest(capabilities=['display:card', 'media:play', 'panel'], limits={}))
        self.publish(blob, 1)
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        self.refused('app_capability_missing', self.store.act, 'boo', 'media.play', {'media': 'face', 'surface': 'stage'}, 'r')

    def test_action_is_refused_when_audit_cannot_be_written(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        (self.root / 'audit.jsonl').unlink()
        (self.root / 'audit.jsonl').mkdir()
        self.refused('audit_unavailable', self.store.act, 'boo', 'media.play', {'media': 'creak', 'surface': 'audio'}, 'r')
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start'], [])

    def test_update_needs_new_consent_and_uninstall_removes_files(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        blob = package(self.pub_key, m=manifest(version='1.0.1', revision=2))
        self.publish(blob, 2)
        self.store.refresh()
        updated = self.store.install('boo')
        self.assertEqual((updated['status'], updated['grant_revision']), ('pending_consent', app['grant_revision'] + 1))
        self.assertEqual(json.loads((self.root / 'media.json').read_text())['assets'], {})
        self.assertEqual([p.name for p in (self.root / 'installed/boo').iterdir()], [P.sha256(blob)])
        self.publish(self.good, 3)
        self.store.refresh()
        self.refused('app_revision_rollback', self.store.install, 'boo')
        self.store.uninstall('boo')
        self.assertFalse((self.root / 'installed/boo').exists())

    def test_helper_request_shape_is_closed(self):
        for raw in (b'{"op":"status"}', b'{"op":"exec","cmd":"id"}\n', b'{"op":"status","path":"/"}\n',
                    b'{"op":"act","id":"boo","verb":"media.play","args":{},"request_id":"' + b'x' * 65 + b'"}\n'):
            with self.assertRaises(P.PackageError):
                H.decode(raw)
        self.assertEqual(H.decode(b'{"op":"status"}\n'), {'op': 'status'})


class Auth:
    async def check(self, password=None):
        return 'epoch' if password in (None, 'right') else None


class StoreClient:
    """The routes' helper client, backed by a real Store in a temp dir."""
    def __init__(self, store):
        self.store, self.calls = store, []

    async def request(self, value):
        self.calls.append(value)
        return H.run(self.store, dict(value))


class Routes(unittest.IsolatedAsyncioTestCase, StoreCase):
    @classmethod
    def setUpClass(cls):
        Keys.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        Keys.tearDownClass.__func__(cls)

    async def asyncSetUp(self):
        StoreCase.setUp(self)
        self.ctl_dir = tempfile.TemporaryDirectory()
        self.helper = StoreClient(self.store)
        self.control = R.Control(Path(self.ctl_dir.name), auth=Auth(), clock=lambda: 1000., utc=lambda: 2000000000.)
        self.origin = 'https://mirror.test:8443'
        self.headers = {'Host': 'mirror.test:8443', 'Origin': self.origin}
        app = R.create_app(self.control, origin=self.origin, networks=['127.0.0.0/8'], apps_client=self.helper)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.control.close()
        self.ctl_dir.cleanup()
        StoreCase.tearDown(self)

    async def login(self):
        r = await self.client.post('/owner/login', json={'password': 'right'}, headers=self.headers)
        v = await r.json()
        return {**self.headers, 'Cookie': r.headers['Set-Cookie'].split(';')[0], 'X-CSRF-Token': v['csrf']}

    async def post(self, path, value, headers):
        r = await self.client.post(path, json=value, headers=headers)
        return r.status, await r.json()

    async def test_agents_anonymous_and_missing_csrf_get_nothing(self):
        for method, path in (('GET', '/owner/apps'), ('POST', '/owner/apps/store/refresh'), ('POST', '/owner/apps/boo/actions'),
                             ('GET', '/owner/apps/boo/media/face/clip')):
            r = await self.client.request(method, path, json={}, headers={**self.headers, 'Authorization': 'Bearer key'})
            self.assertEqual(r.status, 401)
        h = await self.login()
        status, value = await self.post('/owner/apps/store/refresh', {}, {k: v for k, v in h.items() if k != 'X-CSRF-Token'})
        self.assertEqual((status, value['error']), (403, 'csrf_required'))
        self.assertEqual(self.helper.calls, [])

    async def test_store_install_consent_play_card_and_stop(self):
        h = await self.login()
        status, value = await self.post('/owner/apps/store/refresh', {}, h)
        self.assertEqual((status, value['store']['apps'][0]['id'], value['store']['apps'][0]['installed']), (200, 'boo', False))
        status, value = await self.post('/owner/apps/store/install', {'id': 'boo'}, h)
        app = value['installed']
        self.assertEqual((status, app['status'], app['panel'], app['publisher']), (200, 'pending_consent', None, 'LumenOS'))
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual((status, value['error']), (409, 'app_not_granted'))
        self.assertEqual(self.control.messages, {})
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': app['grant_revision']}, h)
        self.assertEqual((status, value['installed']['status'], value['installed']['panel']), (200, 'granted', PANEL))
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual((status, value['installed']['playing']['media']), (200, 'creak'))
        card = self.control.messages[('app_boo', 'playing')]['message']
        self.assertEqual((card['placement'], card['title'], card['dismissible']), ('card', 'Boo is playing', False))
        self.assertIn('Creaky door', card['content']['body'])
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        self.assertEqual((status, value['installed']['playing']), (200, None))
        self.assertEqual(self.control.messages, {})

    async def test_failed_start_takes_the_card_down(self):
        h = await self.login()
        await self.post('/owner/apps/store/refresh', {}, h)
        app = (await self.post('/owner/apps/store/install', {'id': 'boo'}, h))[1]['installed']
        await self.post('/owner/apps/boo/consent', {'grant_revision': app['grant_revision']}, h)
        self.media.asset = 'something-else'
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'face', 'surface': 'stage'}}, h)
        self.assertEqual((status, value['error']), (409, 'media_busy'))
        self.assertEqual(self.control.messages, {})

    async def test_media_route_serves_only_granted_install_files(self):
        routes = sys.modules['lumenos_apps_routes']
        old = routes.APPS_ROOT, routes.OWNER_UID
        routes.APPS_ROOT, routes.OWNER_UID = self.root / 'installed', __import__('os').geteuid()
        try:
            h = await self.login()
            await self.post('/owner/apps/store/refresh', {}, h)
            self.root.chmod(0o755)
            app = (await self.post('/owner/apps/store/install', {'id': 'boo'}, h))[1]['installed']
            r = await self.client.get('/owner/apps/boo/media/face/clip', headers=h)
            self.assertEqual(r.status, 409)
            await self.post('/owner/apps/boo/consent', {'grant_revision': app['grant_revision']}, h)
            r = await self.client.get('/owner/apps/boo/media/face/clip', headers={**h, 'Range': 'bytes=0-99'})
            self.assertEqual((r.status, r.headers['Content-Type'], len(await r.read())), (206, 'video/mp4', 100))
            self.assertIn("media-src 'self'", r.headers['Content-Security-Policy'])
            r = await self.client.get('/owner/apps/boo/media/face/poster', headers=h)
            self.assertEqual((r.status, await r.read()), (200, POSTER))
            for path in ('/owner/apps/boo/media/..%2Fpanel/clip', '/owner/apps/boo/media/face/source', '/owner/apps/boo/media/creak/poster'):
                r = await self.client.get(path, headers=h)
                self.assertEqual(r.status, 404, path)
            r = await self.client.get('/owner/apps/boo/media/face/clip', headers={k: v for k, v in h.items() if k != 'Cookie'})
            self.assertEqual(r.status, 401)
        finally:
            routes.APPS_ROOT, routes.OWNER_UID = old


if __name__ == '__main__':
    unittest.main()
