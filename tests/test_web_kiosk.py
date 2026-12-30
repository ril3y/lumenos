"""Offline packaging/HTTP/launch tests. No target ELF, Wayland, GPU or camera."""
import copy
import hashlib
import importlib.machinery
import importlib.util
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest import mock
import urllib.error
import urllib.request

REPO = Path(__file__).resolve().parents[1]


def load(name, relative):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / relative))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec); loader.exec_module(mod)
    return mod


PREP = load('web_prepare', 'image/prepare-web-kiosk.py')
LAUNCH = load('web_launch', 'services/lumenos-kiosk/lumenos-kiosk-launch')
WEB = load('web_server', 'services/lumenos-kiosk/lumenos-web')
UI_PREP = load('web_ui_prepare', 'image/prepare-ui-release.py')
CONDITIONS = load('web_conditions', 'ui/lumenos-ui/lumenos-conditions.py')
BRIEF = load('web_brief', 'ui/lumenos-ui/lumenos-brief.py')


import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_release_fixture as UI_FIXTURE  # noqa: E402


def staged(root):
    (root / 'home/mirror').mkdir(parents=True)
    zone = root / 'usr/share/zoneinfo/America/New_York'
    zone.parent.mkdir(parents=True); zone.write_bytes(b'fixture tzdata')
    return PREP.install(root)


def staged_ui(root):
    cache = root / '.ui-cache'
    lock = UI_FIXTURE.build(cache)
    return UI_PREP.prepare(lock, root, cache)


class Packaging(unittest.TestCase):
    def test_source_install_receipt_modes_links_and_no_owner_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); receipt = staged(root)
            PREP.validate(root, receipt, owner=os.geteuid())
            self.assertEqual(receipt['state'], 'installed')
            self.assertFalse(receipt['hardware_qualified'])
            self.assertEqual(os.readlink(root / 'home/mirror/lumenos'), '/opt/lumenos/ui/current/www')
            self.assertIn('usr/local/sbin/lumenos-update', receipt['files'])
            self.assertFalse(any(name.startswith(PREP.WEB) for name in receipt['files']))
            self.assertEqual((root / 'etc/timezone').read_text(), 'America/New_York\n')
            self.assertFalse(list((root / PREP.WEB).rglob('*.json')))
            self.assertFalse((root / 'etc/lumenos/settings.json').exists())
            self.assertFalse(list(root.glob('etc/lumenos/sensors/enable-*')))
            self.assertNotIn('tests/', '\n'.join(receipt['files']))
            self.assertNotIn('192.168.', (root / 'etc/lumenos/kiosk.conf').read_text())

    def test_source_mutation_and_permissions_fail_root_check(self):
        for change in ('bytes', 'mode'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); receipt = staged(root)
                target = root / 'usr/local/sbin/lumenos-kiosk-launch'
                if change == 'bytes': target.write_text('changed')
                else: target.chmod(0o777)
                with self.assertRaises(ValueError): PREP.validate(root, receipt, os.geteuid())

    def test_receipt_cannot_omit_a_required_asset_or_claim_hardware_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); receipt = staged(root)
            for field in ('file', 'hardware', 'link', 'input'):
                bad = copy.deepcopy(receipt)
                if field == 'file': bad['files'].pop(next(iter(bad['files'])))
                elif field == 'hardware': bad['hardware_qualified'] = True
                elif field == 'link': bad['symlinks']['etc/localtime'] = '/etc/shadow'
                else: bad['url'] = bad['url'].replace('input=native', 'input=browser')
                with self.subTest(field=field), self.assertRaises(ValueError): PREP.validate_receipt(bad)

    def test_destination_symlink_cannot_escape_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'usr').symlink_to('/usr')
            with self.assertRaisesRegex(ValueError, 'symlink'): PREP.install(root)

    def test_operator_home_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); receipt = staged(root)
            (root / PREP.RECEIPT).unlink()
            with self.assertRaisesRegex(ValueError, 'operator home'): PREP.install(root)
            self.assertTrue((root / 'home/mirror/lumenos').is_symlink())

    def test_native_input_is_selected_and_services_cannot_activate_camera_dim(self):
        for unit in PREP.UNITS:
            text = (REPO / 'services/lumenos-kiosk' / (unit + '.service')).read_text()
            self.assertIn('User=' + ('lumenos-web' if unit == 'lumenos-web' else 'mirror'), text); self.assertIn('Restart=no', text)
            self.assertNotIn('Before=NetworkManager', text)
            self.assertNotIn('Requires=lumenos-dim', text)
            self.assertNotIn('WEBKIT_DISABLE_SANDBOX', text.replace('# RestrictNamespaces, a second PAM/VT session, or WEBKIT_DISABLE_SANDBOX.', ''))
        script = (REPO / 'ui/lumenos-ui/gestures.js').read_text()
        self.assertIn('get("input") === "native"', script)
        self.assertNotIn('--set-permissions=all', (REPO / 'services/lumenos-kiosk/lumenos-kiosk-launch').read_text())

    def test_conditions_waits_for_clock_inside_start_without_gating_boot(self):
        import re, shlex, subprocess, time
        text = (REPO / 'services/lumenos-kiosk/lumenos-conditions.service').read_text()
        unit = [l for l in text.splitlines() if l.strip() and not l.startswith('#')]
        get = lambda k: [l.split('=', 1)[1] for l in unit if l.startswith(k + '=')]
        # WantedBy=multi-user.target orders that target after this unit's start job,
        # so nothing may make the start job wait: no pre-start work, no online/time
        # target ordering, and Type=exec (active as soon as ExecStart runs).
        self.assertEqual(get('Type'), ['exec'])
        self.assertEqual(get('ExecStartPre'), [])
        after = ' '.join(get('After')).split()
        for target in ('network-online.target', 'time-sync.target'):
            self.assertNotIn(target, after); self.assertNotIn(target, ' '.join(get('Wants')))
        self.assertFalse(any(l.startswith(('Before=', 'Requires=', 'RequiredBy=')) for l in unit))
        [start] = get('ExecStart')
        self.assertNotRegex(start.replace('$$', ''), r'\$', 'bare $ would be expanded by systemd')
        self.assertTrue(start.rstrip("'").endswith('exec /usr/bin/python3 -I /opt/lumenos/ui/current/lib/lumenos-conditions.py'))
        budget = int(re.search(r'-lt (\d+)', start).group(1))
        self.assertLessEqual(budget, 120)
        # Run the wait as systemd would ($$ -> $), against a fake flag, with python replaced.
        argv = shlex.split(start.replace('$$', '$'))
        script = argv[-1].replace('exec /usr/bin/python3 -I /opt/lumenos/ui/current/lib/lumenos-conditions.py', 'echo started')
        with tempfile.TemporaryDirectory() as tmp:
            flag = Path(tmp) / 'synchronized'; flag.touch()
            ready = script.replace('/run/systemd/timesync/synchronized', str(flag))
            t0 = time.monotonic(); out = subprocess.run(argv[:-1] + [ready], capture_output=True, text=True, timeout=10)
            self.assertEqual(out.stdout.strip(), 'started'); self.assertLess(time.monotonic() - t0, 2)
            offline = ready.replace(str(flag), str(flag) + '-absent').replace('-lt %d' % budget, '-lt 2')
            t0 = time.monotonic(); out = subprocess.run(argv[:-1] + [offline], capture_output=True, text=True, timeout=10)
            self.assertEqual(out.stdout.strip(), 'started', 'an offline Mirror still starts the fetcher')
            self.assertGreaterEqual(time.monotonic() - t0, 1.5)

    def test_missing_location_and_model_do_not_fetch_or_invent_data(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(CONDITIONS, 'CONF', '/missing/config'):
            cfg = CONDITIONS.load_conf()
        with mock.patch.object(CONDITIONS, '_get') as fetch:
            with self.assertRaisesRegex(ValueError, 'not configured'): CONDITIONS.fetch_weather(cfg)
            with self.assertRaisesRegex(ValueError, 'not configured'): CONDITIONS.fetch_tide(cfg)
            fetch.assert_not_called()
        with mock.patch.object(BRIEF, 'LLM_URL', ''), mock.patch.object(BRIEF.urllib.request, 'urlopen') as fetch:
            with self.assertRaisesRegex(ValueError, 'not configured'): BRIEF.ask_llm('fixture')
            fetch.assert_not_called()

    def test_zip_resolves_once_and_forecast_is_five_clean_days(self):
        with mock.patch.dict(os.environ, {'ZIP': '99950'}, clear=True), mock.patch.object(CONDITIONS, 'CONF', '/missing/config'):
            cfg = CONDITIONS.load_conf()
        days = ['2026-12-0%d' % d for d in range(1, 8)]
        forecast = {'current': {'temperature_2m': 71.6, 'weather_code': 0}, 'daily': {
            'time': days, 'weather_code': [0, 3, 61, 95, 2, 0, 0],
            'temperature_2m_max': [78.1, 76, None, 80, 81, 82, 83], 'temperature_2m_min': [61, 60, 59, 62, 63, 64, 65],
            'precipitation_probability_max': [5, 10, 80, 60, None, 0, 0]}}
        places = {'results': [{'latitude': 1.0, 'longitude': 2.0, 'postcodes': ['11111']},
                              {'latitude': 55.5, 'longitude': -131.5, 'postcodes': ['99950', '99901']}]}
        with mock.patch.object(CONDITIONS, '_get', side_effect=[places, forecast, forecast]) as fetch:
            weather = CONDITIONS.fetch_weather(cfg)
            CONDITIONS.fetch_weather(cfg)
        urls = [call.args[0] for call in fetch.call_args_list]
        self.assertEqual(len(urls), 3)                       # geocoded once, then reused
        self.assertIn('geocoding-api.open-meteo.com', urls[0]); self.assertIn('name=99950', urls[0]); self.assertIn('countryCode=US', urls[0])
        self.assertIn('latitude=55.5', urls[1]); self.assertIn('forecast_days=5', urls[1]); self.assertNotIn('99950', urls[1])
        self.assertEqual((weather['temp'], weather['tempF']), ('72°', 71.6))
        self.assertEqual([d['date'] for d in weather['forecast']], [days[0], days[1], days[3], days[4]])   # day 3 has no high
        self.assertEqual(weather['forecast'][0], {'date': days[0], 'hiF': 78.1, 'loF': 61, 'desc': 'Clear', 'rainPct': 5})
        self.assertIsNone(weather['forecast'][3]['rainPct'])
        for bad_zip, found in (('99950', {'results': [{'latitude': 1.0, 'longitude': 2.0, 'postcodes': ['11111']}]}),
                               ('99950', {}), ('x; rm', None)):
            cfg = dict(cfg, LAT='', LON='', ZIP=bad_zip)
            with mock.patch.object(CONDITIONS, '_get', return_value=found) as fetch, self.assertRaises(ValueError):
                CONDITIONS.fetch_weather(cfg)
            self.assertEqual(fetch.call_count, 0 if found is None else 1)
        cfg = dict(cfg, LAT='10', LON='20', ZIP='99950')     # explicit coordinates win: no geocoding
        with mock.patch.object(CONDITIONS, '_get', return_value=forecast) as fetch:
            CONDITIONS.fetch_weather(cfg)
        self.assertEqual(fetch.call_count, 1); self.assertIn('latitude=10', fetch.call_args.args[0])

    def test_missing_runtime_or_wrong_architecture_refused(self):
        required = [p.strip() for p in (REPO/'image/required-web-packages.txt').read_text().splitlines()
                    if p.strip() and not p.startswith('#')]
        valid = {'target_architecture':'arm64', 'packages':[
            {'package':p, 'version':'fixture', 'architecture':'arm64'} for p in required]}
        PREP.validate_packages(valid)
        for change in ('missing', 'arch', 'version'):
            value=copy.deepcopy(valid)
            if change=='missing':value['packages'].pop()
            elif change=='arch':value['packages'][0]['architecture']='amd64'
            else:value['packages'][0]['version']=''
            with self.subTest(change=change),self.assertRaises(ValueError):PREP.validate_packages(value)


class Readiness(unittest.TestCase):
    def test_allowlisted_environment_no_parent_loader_camera_proxy_or_timezone(self):
        info = SimpleNamespace(st_uid=1234, st_mode=stat.S_IFDIR | 0o700)
        record = {'state': 'ready', 'uid': 1234, 'socket': '/run/user/1234/wayland-lumenos'}
        with mock.patch.dict(os.environ, {'LD_AUDIT': '/evil', 'WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS': '1',
                                         'ETNA_MESA_DEBUG': 'x', 'TZ': 'UTC', 'HTTP_PROXY': 'x'}):
            env = LAUNCH.client_environment(record, 1234, '/home/mirror', '/cache', '/data', info)
        self.assertEqual(env['WAYLAND_DISPLAY'], 'wayland-lumenos')
        self.assertFalse(set(env) & {'LD_AUDIT', 'TZ', 'HTTP_PROXY', 'ETNA_MESA_DEBUG',
                                     'WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS'})
        with self.assertRaises(ValueError): LAUNCH.client_environment(record, 0, '/root', '/cache', '/data', info)

    def test_registry_requires_advertised_interface_not_socket_or_error(self):
        self.assertTrue(LAUNCH.registry_ready("interface: 'xdg_wm_base', version: 6, name: 17\n"))
        # Debian wayland-utils 1.2.0 uses %-45s and %2u padded columns.
        self.assertTrue(LAUNCH.registry_ready("interface: %-45s version: %2u, name: %2u\n" % ("'xdg_wm_base',", 6, 17)))
        for output in ('socket exists', "error: missing xdg_wm_base", "interface: 'wl_compositor', version: 5, name: 1"):
            self.assertFalse(LAUNCH.registry_ready(output))

    def test_retry_bounded_and_success_requires_registry_and_http(self):
        now = [0.0]
        def sleep(n): now[0] += n
        with self.assertRaisesRegex(ValueError, 'bounded'):
            LAUNCH.wait_ready({}, 'x', seconds=1, clock=lambda: now[0], sleep=sleep,
                              run=lambda *a, **k: '', probe=lambda _: True)
        self.assertLessEqual(now[0], 1.25)
        LAUNCH.wait_ready({}, 'x', run=lambda *a, **k: "interface: 'xdg_wm_base', version: 1, name: 3\n",
                          probe=lambda _: True)

    def test_http_probe_binds_exact_component(self):
        def opener(url, timeout):
            self.assertEqual(timeout, 1)
            return io.BytesIO(body)
        body = b'{"api":1,"component_sha256":"abc","ui_version":"0.1.0","ui_manifest_sha256":"d"}'
        self.assertTrue(LAUNCH.http_ready('abc', opener))
        self.assertFalse(LAUNCH.http_ready('other', opener))
        body = b'{"api":1,"component_sha256":"abc"}'
        self.assertFalse(LAUNCH.http_ready('abc', opener))


class Http(unittest.TestCase):
    def test_only_allowlisted_assets_and_bounded_json_are_served(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); receipt = staged(root); staged_ui(root)
            feed = root / 'scalar.json'; feed.write_text('{"awake":true}')
            release, manifest = WEB.current_release(root / 'opt/lumenos/ui')
            server = ThreadingHTTPServer(('127.0.0.1', 0), WEB.handler(release, manifest,
                json.dumps(receipt).encode(), {'/ui/lumenos-ui/state.json': str(feed)}))
            thread = Thread(target=server.serve_forever, daemon=True); thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(base + '/ui/lumenos-ui/?kiosk=1') as response:
                    self.assertIn(b'LumenOS', response.read())
                    self.assertIn('camera=()', response.headers['Permissions-Policy'])
                    self.assertTrue(response.url.endswith('?kiosk=1&input=native'))
                with opener.open(base + '/ui/lumenos-ui/state.json') as response:
                    self.assertTrue(json.load(response)['awake'])
                with opener.open(base + '/ui/lumenos-ui/logos/LumenOS-daybreak.svg') as response:
                    self.assertIn(b'<svg', response.read())
                with opener.open(base + '/healthz') as response:
                    health = json.load(response)
                self.assertEqual(health['ui_version'], '0.1.0')
                self.assertEqual(health['component_sha256'], hashlib.sha256(json.dumps(receipt).encode()).hexdigest())
                for path in ('/../../etc/passwd', '/ui/lumenos-ui/lumenos-brief.py', '/ui/lumenos-ui/../lib/lumenos-conditions.py',
                             '/lib/lumenos-conditions.py', '/design/', '/ui/lumenos-ui/tests/browser.html', '/ui/lumenos-ui/manifest.json'):
                    with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as error:
                        opener.open(base + path)
                    self.assertEqual(error.exception.code, 404)
                feed.unlink(); feed.symlink_to('/etc/passwd')
                with self.assertRaises(urllib.error.HTTPError) as error: opener.open(base + '/ui/lumenos-ui/state.json')
                self.assertEqual(error.exception.code, 503)
                asset = release / 'www/index.html'; before = asset.read_bytes()
                asset.write_bytes(bytes([before[0] ^ 1]) + before[1:])
                self.assertEqual(asset.stat().st_size, len(before), 'same-size tampering isolates the per-asset SHA check')
                with self.assertRaises(urllib.error.HTTPError) as error: opener.open(base + '/ui/lumenos-ui/')
                self.assertEqual(error.exception.code, 503)
            finally:
                server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_media_api_needs_exact_origin_header_and_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); receipt = staged(root); staged_ui(root)
            release, manifest = WEB.current_release(root / 'opt/lumenos/ui')
            sent = []
            def media(request):
                sent.append(request)
                return {'ok': True, 'echo': request['op']}
            server = ThreadingHTTPServer(('127.0.0.1', 0), WEB.handler(release, manifest,
                json.dumps(receipt).encode(), {}, media))
            thread = Thread(target=server.serve_forever, daemon=True); thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            good = {'Origin': WEB.ORIGIN, 'X-LumenOS-Request': '1', 'Content-Type': 'application/json'}
            def post(path, body, headers=good):
                request = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers=headers, method='POST')
                with opener.open(request) as response:
                    return json.load(response)
            try:
                self.assertEqual(post('/api/media/start', {'request_id': 'r1', 'asset_id': 'demo-video'})['echo'], 'start')
                self.assertEqual(sent[-1], {'op': 'start', 'request_id': 'r1', 'asset_id': 'demo-video'})
                self.assertEqual(post('/api/media/stop', {})['echo'], 'stop')
                with opener.open(base + '/api/media/status') as response:
                    self.assertEqual(json.load(response)['echo'], 'status')
                count = len(sent)
                for headers, code in (({**good, 'Origin': 'http://evil.test'}, 403),
                                      ({k: v for k, v in good.items() if k != 'Origin'}, 403),
                                      ({k: v for k, v in good.items() if k != 'X-LumenOS-Request'}, 403),
                                      ({**good, 'Content-Type': 'text/plain'}, 403)):
                    with self.subTest(headers=headers), self.assertRaises(urllib.error.HTTPError) as error:
                        post('/api/media/start', {'request_id': 'r2', 'asset_id': 'loop'}, headers)
                    self.assertEqual(error.exception.code, code)
                for body in ({'request_id': 'r3', 'asset_id': '/etc/passwd'}, {'request_id': 'r3'},
                             {'request_id': 'x' * 65, 'asset_id': 'loop'}, {'request_id':'r','asset_id':'app_boo_sound'},
                             {'request_id':'r','asset_id':'chime','lease_s':3}, ['loop']):
                    with self.subTest(body=body), self.assertRaises(urllib.error.HTTPError) as error:
                        post('/api/media/start', body)
                    self.assertEqual(error.exception.code, 400)
                with self.assertRaises(urllib.error.HTTPError) as error:
                    post('/api/media/exec', {})
                self.assertEqual(error.exception.code, 404)
                self.assertEqual(len(sent), count, 'refused requests never reach the manager')
            finally:
                server.shutdown(); server.server_close(); thread.join(timeout=2)


class CurrentRelease(unittest.TestCase):
    def test_current_must_name_a_real_version_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'ui'
            (base / '0.1.0').mkdir(parents=True)
            (base / '0.1.0/manifest.json').write_text('{}')
            (base / 'elsewhere').mkdir()
            (base / '0.2.0').symlink_to('elsewhere')
            for target in ('../../etc', 'elsewhere', '0.2.0', '/opt/lumenos/ui/0.1.0'):
                link = base / 'current'
                if os.path.lexists(link): link.unlink()
                link.symlink_to(target)
                with self.subTest(target=target), self.assertRaises((ValueError, OSError)):
                    WEB.current_release(base)
            (base / 'current').unlink(); (base / 'current').symlink_to('0.1.0')
            release, manifest = WEB.current_release(base)
            self.assertEqual(release, base / '0.1.0'); self.assertEqual(manifest, b'{}')


class SandboxProfile(unittest.TestCase):
    def test_share_paths_the_web_sandbox_cannot_see_are_dropped(self):
        prefix = '/opt/lumenos/mesa/x'
        env = LAUNCH.sandbox_profile_environment({
            'LD_LIBRARY_PATH': prefix + '/lib', 'GBM_BACKENDS_PATH': prefix + '/lib/gbm',
            '__EGL_VENDOR_LIBRARY_FILENAMES': prefix + '/share/glvnd/egl_vendor.d/50_mesa.json',
            'DRIRC_CONFIGDIR': prefix + '/share/drirc.d'})
        self.assertEqual(env, {'LD_LIBRARY_PATH': prefix + '/lib', 'GBM_BACKENDS_PATH': prefix + '/lib/gbm'})


if __name__ == '__main__':
    unittest.main()

class ControlBridge(unittest.TestCase):
    def test_fixed_control_feed_and_revision_bound_dismissal(self):
        calls=[]
        def control(method,path,payload=None):
            calls.append((method,path,payload));return {'display':{'schema':1,'generation':'synthetic','seq':1,'entries':[]}}
        with tempfile.TemporaryDirectory()as folder:
            server=ThreadingHTTPServer(('127.0.0.1',0),WEB.handler(Path(folder),b'{"version":"1.0.0","files":[]}',b'{}',control=control))
            thread=Thread(target=server.serve_forever,daemon=True);thread.start()
            url=f'http://127.0.0.1:{server.server_port}'
            try:
                with urllib.request.urlopen(urllib.request.Request(url+'/api/display',headers={'Host':'127.0.0.1:8080'}))as r:self.assertEqual(r.status,200)
                with urllib.request.urlopen(urllib.request.Request(url+'/api/display',headers={'Host':'127.0.0.1:8080','X-LumenOS-Layout':'regions-v2'}))as r:self.assertEqual(r.status,200)
                with self.assertRaises(urllib.error.HTTPError)as cm:urllib.request.urlopen(url+'/api/display')
                self.assertEqual(cm.exception.code,403)
                payload=json.dumps({'publisher':'agent','id':'card','revision':2}).encode()
                headers={'Origin':WEB.ORIGIN,'X-LumenOS-Request':'1','Content-Type':'application/json'}
                req=urllib.request.Request(url+'/api/display/dismiss',data=payload,headers=headers)
                with urllib.request.urlopen(req)as r:self.assertEqual(r.status,200)
                self.assertEqual(calls,[('GET','/display',None),('GET','/display?layout=regions-v2',None),('POST','/dismiss',{'publisher':'agent','id':'card','revision':2})])
                req=urllib.request.Request(url+'/api/display/dismiss',data=payload,headers={'Content-Type':'application/json'})
                with self.assertRaises(urllib.error.HTTPError)as cm:urllib.request.urlopen(req)
                self.assertEqual(cm.exception.code,403);self.assertEqual(len(calls),3)
            finally:server.shutdown();server.server_close();thread.join(2)

class IndicatorBridge(unittest.TestCase):
    def test_indicator_poll_and_renderer_ack_are_fixed_kiosk_operations(self):
        calls=[]
        def control(method,path,payload=None):
            calls.append((method,path,payload));return {'status':'acknowledged'}if path=='/ack'else {'indicator':{'kind':None,'seq':4},'voice':{'state':'idle','request_id':None,'text':None,'level':None,'seq':9}}
        with tempfile.TemporaryDirectory()as folder:
            server=ThreadingHTTPServer(('127.0.0.1',0),WEB.handler(Path(folder),b'{"version":"1.0.0","files":[]}',b'{}',control=control))
            thread=Thread(target=server.serve_forever,daemon=True);thread.start()
            url=f'http://127.0.0.1:{server.server_port}'
            def code(request):
                try:
                    with urllib.request.urlopen(request)as r:return r.status
                except urllib.error.HTTPError as error:return error.code
            try:
                self.assertEqual(code(urllib.request.Request(url+'/api/display/indicator',headers={'Host':'127.0.0.1:8080'})),200)
                self.assertEqual(code(urllib.request.Request(url+'/api/display/indicator')),403)
                self.assertEqual(code(urllib.request.Request(url+'/api/display/indicator?x=1',headers={'Host':'127.0.0.1:8080'})),400)
                headers={'Origin':WEB.ORIGIN,'X-LumenOS-Request':'1','Content-Type':'application/json'}
                ack={'indicator_seq':4,'voice_seq':9,'indicator':'cleared','voice':'cleared'}
                self.assertEqual(code(urllib.request.Request(url+'/api/display/ack',data=json.dumps(ack).encode(),headers=headers)),200)
                card={'publisher':'app_boo','id':'playing','revision':3,'generation':'a'*32,'state':'shown'}
                self.assertEqual(code(urllib.request.Request(url+'/api/display/ack',data=json.dumps({**ack,'card':card}).encode(),headers=headers)),200)
                self.assertEqual(code(urllib.request.Request(url+'/api/display/ack',data=json.dumps({**ack,'epoch':'b'*32}).encode(),headers=headers)),200)
                for bad_epoch in (None,True,[],{},'x','b'*33):
                    self.assertEqual(code(urllib.request.Request(url+'/api/display/ack',data=json.dumps({**ack,'epoch':bad_epoch}).encode(),headers=headers)),400,bad_epoch)
                for bad_card in ({**card,'generation':'nope'},{k:v for k,v in card.items() if k!='generation'},{**card,'state':'visible'},{**card,'revision':0},{**card,'revision':True},{**card,'publisher':'../x'},{**card,'extra':1},'shown'):
                    self.assertEqual(code(urllib.request.Request(url+'/api/display/ack',data=json.dumps({**ack,'card':bad_card}).encode(),headers=headers)),400,bad_card)
                for bad in ({**ack,'indicator':'visible'},{**ack,'voice':True},{'indicator_seq':4,'voice_seq':9,'visible':True},{**ack,'indicator_seq':-1},{**ack,'voice_seq':True},{'indicator_seq':4,'indicator':'shown'},{**ack,'extra':1}):
                    self.assertEqual(code(urllib.request.Request(url+'/api/display/ack',data=json.dumps(bad).encode(),headers=headers)),400,bad)
                self.assertEqual(code(urllib.request.Request(url+'/api/display/ack',data=json.dumps(ack).encode(),headers={'Content-Type':'application/json'})),403)
                self.assertEqual(calls,[('GET','/indicator',None),('POST','/ack',ack),('POST','/ack',{**ack,'card':card}),('POST','/ack',{**ack,'epoch':'b'*32})])
            finally:server.shutdown();server.server_close();thread.join(2)
