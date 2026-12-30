"""Owner Voice routes: owner cookie/CSRF/Origin/password, microphone master, fixed helper ops,
the registered wakeword service through the service-control client, token never echoed."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
sys.path.insert(0, str(BASE))
import runtime as R  # noqa: E402

spec = importlib.util.spec_from_file_location('voice_routes_under_test', BASE / 'voice_routes.py')
VR = importlib.util.module_from_spec(spec)
spec.loader.exec_module(VR)
REGISTRY = {p.stem: json.loads(p.read_text()) for p in (BASE / 'services').glob('*.json')}
TOKEN = 'synthetic-bridge-token-1234'
SETTINGS = {'threshold': 0.35, 'bridge_url': 'http://192.168.1.50:8765/voice', 'start_timeout_s': 6.0, 'silence_ms': 1300}


class Auth:
    async def check(self, password=None):
        return 'epoch' if password in (None, 'right') else None


class Voice:
    def __init__(self):
        self.calls, self.mic, self.token = [], True, False

    async def request(self, value):
        self.calls.append(value)
        if value['op'] == 'configure':
            self.token = self.token or 'token' in value
        return {'configured': len(self.calls) > 1, 'settings': None, 'config_error': None, 'token_set': self.token, 'microphone_allowed': self.mic}


class Services:
    def __init__(self):
        self.calls, self.row = [], {'mode': 'off', 'active': 'inactive', 'sub': 'dead'}

    def entries(self):
        return REGISTRY

    async def request(self, value):
        self.calls.append(value)
        if value['op'] == 'mode':
            self.row = {'mode': value['mode'], 'active': 'active' if value['mode'] == 'automatic' else 'inactive', 'sub': 'running'}
        return dict(self.row)


class Routes(unittest.IsolatedAsyncioTestCase):
    async def test_logout_during_post_configure_status_never_starts_microphone(self):
        headers=await self.login()
        original=self.services.request
        async def request(value):
            result=await original(value)
            if value['op']=='status' and any(v['op']=='configure'for v in self.voice.calls):
                self.control.sessions.clear()
            return result
        self.services.request=request
        status,value=await self.post('/owner/voice/enable',{'password':'right','settings':SETTINGS},headers)
        self.assertEqual((status,value['error']),(401,'owner_session_expired'))
        self.assertFalse(any(v['op']in ('mode','restart','start')for v in self.services.calls))

    async def test_known_off_failed_unit_is_off_with_history_not_a_missing_stop_action(self):
        headers=await self.login();self.services.row={'mode':'off','active':'failed','result':'signal'}
        response=await self.client.get('/owner/voice',headers=headers);value=await response.json()
        self.assertEqual(value['state'],'off');self.assertFalse(value['enabled'])

    async def test_configuration_check_failure_allows_corrected_settings(self):
        headers=await self.login()
        self.services.row={'mode':'off','active':'failed','runtime_check':{'state':'failed','reason':'configuration-invalid'}}
        status,value=await self.post('/owner/voice/enable',{'password':'right','settings':SETTINGS},headers)
        self.assertEqual(status,200)
        self.assertTrue(any(v['op']=='configure'for v in self.voice.calls))
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.voice, self.services = Voice(), Services()
        self.control = R.Control(Path(self.tmp.name), auth=Auth(), clock=lambda: 1000., utc=lambda: 2000000000.)
        R.indicator_for(self.control).awake=lambda:True
        self.origin = 'https://mirror.test:8443'
        self.headers = {'Host': 'mirror.test:8443', 'Origin': self.origin}
        app = R.create_app(self.control, origin=self.origin, networks=['127.0.0.0/8'], voice_client=self.voice, service_client=self.services)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.control.close()
        self.tmp.cleanup()

    async def login(self):
        r = await self.client.post('/owner/login', json={'password': 'right'}, headers=self.headers)
        v = await r.json()
        return {**self.headers, 'Cookie': r.headers['Set-Cookie'].split(';')[0], 'X-CSRF-Token': v['csrf']}

    async def post(self, path, value, headers):
        r = await self.client.post(path, json=value, headers=headers)
        return r.status, await r.json()

    async def test_agents_and_anonymous_get_nothing(self):
        for method, path, value in [('GET', '/owner/voice', None), ('POST', '/owner/voice/enable', {'password': 'right', 'settings': SETTINGS}), ('POST', '/owner/voice/disable', {})]:
            r = await self.client.request(method, path, json=value, headers={**self.headers, 'Authorization': 'Bearer key'})
            self.assertEqual(r.status, 401)
        self.assertEqual((self.voice.calls, self.services.calls), ([], []))

    async def test_read_is_same_origin_and_shows_status_without_secrets(self):
        h = await self.login()
        r = await self.client.get('/owner/voice', headers={k: v for k, v in h.items() if k != 'Origin'})
        self.assertEqual(r.status, 403)
        r = await self.client.get('/owner/voice', headers=h)
        value = await r.json()
        self.assertEqual(r.status, 200)
        self.assertEqual((value['state'], value['enabled'], value['settings'], value['limits']['threshold']), ('off', False, VR.V.DEFAULTS, [0.2, 0.6]))
        self.assertEqual(self.services.calls, [{'op': 'status', 'id': 'wakeword'}])

    async def test_enable_needs_csrf_origin_password_and_never_echoes_token(self):
        h = await self.login()
        value = {'password': 'right', 'settings': SETTINGS, 'token': TOKEN}
        for bad in ({k: v for k, v in h.items() if k != 'X-CSRF-Token'}, {**h, 'Origin': 'https://evil.test'}):
            self.assertEqual((await self.post('/owner/voice/enable', value, bad))[0], 403)
        self.assertEqual((await self.post('/owner/voice/enable', {**value, 'password': 'wrong'}, h))[0], 401)
        self.assertEqual((await self.post('/owner/voice/enable', {'settings': SETTINGS}, h))[0], 400)
        self.assertEqual(self.voice.calls, [])
        status, reply = await self.post('/owner/voice/enable', value, h)
        self.assertEqual(status, 200, reply)
        self.assertEqual((reply['enabled'], reply['state'], reply['token_set']), (True, 'starting', True))
        self.assertNotIn(TOKEN, json.dumps(reply))
        configure = [c for c in self.voice.calls if c['op'] == 'configure']
        self.assertEqual(configure, [{'op': 'configure', 'settings': SETTINGS, 'token': TOKEN}])
        pin = VR.SR.P.policy_pin(REGISTRY['wakeword'])
        self.assertIn({'op': 'mode', 'id': 'wakeword', 'mode': 'automatic', 'policy': pin}, self.services.calls)
        audit = json.dumps(self.control.tokens.db.execute('SELECT * FROM audit').fetchall())
        for secret in (TOKEN, 'right', '192.168.1.50'):
            self.assertNotIn(secret, audit)
        self.assertIn('voice.changed', audit)
        # Saving again while it runs restarts it to pick up the new config.
        status, _ = await self.post('/owner/voice/enable', {'password': 'right', 'settings': SETTINGS}, h)
        self.assertEqual(status, 200)
        self.assertEqual(self.services.calls[-2]['op'], 'restart')

    async def test_microphone_blocked_refuses_before_any_write(self):
        h = await self.login()
        self.voice.mic = False
        status, reply = await self.post('/owner/voice/enable', {'password': 'right', 'settings': SETTINGS}, h)
        self.assertEqual((status, reply['error']), (409, 'voice_microphone_blocked'))
        self.assertEqual([c['op'] for c in self.voice.calls], ['status'])
        self.assertEqual(self.services.calls, [])

    async def test_field_policy(self):
        h = await self.login()
        cases = [({**SETTINGS, 'threshold': 0.7}, 'voice_threshold_invalid'), ({**SETTINGS, 'threshold': True}, 'voice_threshold_invalid'),
                 ({**SETTINGS, 'silence_ms': 100}, 'voice_timing_invalid'), ({**SETTINGS, 'start_timeout_s': 11}, 'voice_timing_invalid'),
                 ({**SETTINGS, 'bridge_url': 'http://8.8.8.8/voice'}, 'voice_bridge_plaintext_lan_only'),
                 ({**SETTINGS, 'bridge_url': 'https://zeus.example/voice'}, 'voice_bridge_ip_required'),
                 ({**SETTINGS, 'bridge_url': 'https://user:pw@192.168.1.5/'}, 'voice_bridge_invalid'),
                 ({**SETTINGS, 'bridge_url': 'file:///etc/passwd'}, 'voice_bridge_invalid'),
                 ({**SETTINGS, 'bridge_url': None}, 'voice_bridge_required'), ({**SETTINGS, 'unit': 'sshd'}, 'voice_fields_invalid')]
        for settings, code in cases:
            status, reply = await self.post('/owner/voice/enable', {'password': 'right', 'settings': settings}, h)
            self.assertEqual((status, reply['error']), (400, code), settings)
        for token in ('short', 'has space inside', 'x' * 513):
            status, reply = await self.post('/owner/voice/enable', {'password': 'right', 'settings': SETTINGS, 'token': token}, h)
            self.assertEqual((status, reply['error']), (400, 'voice_token_invalid'))
        status, _ = await self.post('/owner/voice/enable', {'password': 'right', 'settings': {**SETTINGS, 'bridge_url': 'https://203.0.113.9:443/v'}}, h)
        self.assertEqual(status, 200, 'https may reach a routable IP literal')

    async def test_disable_works_without_pam_and_uses_fixed_service_op(self):
        h = await self.login()
        with mock.patch.object(self.control.auth, 'check', side_effect=OSError('PAM down')):
            status, reply = await self.post('/owner/voice/disable', {}, h)
        self.assertEqual(status, 200, reply)
        self.assertEqual(self.services.calls[0], {'op': 'mode', 'id': 'wakeword', 'mode': 'off', 'policy': VR.SR.P.policy_pin(REGISTRY['wakeword'])})
        self.assertEqual((await self.post('/owner/voice/disable', {'unit': 'x'}, h))[0], 400)
        self.assertEqual((await self.post('/owner/voice/disable', {}, {k: v for k, v in h.items() if k != 'X-CSRF-Token'}))[0], 403)

    async def test_status_reports_armed_and_last_wake_without_transcript(self):
        h = await self.login()
        await self.post('/owner/voice/enable', {'password': 'right', 'settings': SETTINGS}, h)
        ind = R.indicator_for(self.control)
        ind.awake = lambda: True
        ind.leases['x'] = {'kind': 'mic-listening', 'created': 0, 'expires': 10 ** 9, 'hold': 10 ** 9, 'confirmed': True, 'revoked': False}
        ind._refresh_kind();ind.acknowledge(ind.indicator_seq,ind.voice_seq,'shown','cleared')
        ind.last_wake_utc, ind.last_result = 1999999990, 'answered'
        ind.voice = {'state': 'thinking', 'request_id': '0' * 16, 'text': 'secret words', 'level': None, 'expires': 10 ** 9}
        r = await self.client.get('/owner/voice', headers=h)
        value = await r.json()
        self.assertEqual((value['state'], value['last_wake_utc'], value['last_result']), ('armed', 1999999990, 'answered'))
        self.assertNotIn('secret words', json.dumps(value))
    async def test_unconfirmed_or_revoked_glyph_is_not_reported_as_listening(self):
        h=await self.login();await self.post('/owner/voice/enable',{'password':'right','settings':SETTINGS},h)
        ind=R.indicator_for(self.control);ind.awake=lambda:True
        for revoked in (False,True):
            ind.leases['x']={'kind':'mic-listening','created':0,'expires':10**9,'hold':10**9,'confirmed':False,'revoked':revoked}
            response=await self.client.get('/owner/voice',headers=h)
            self.assertEqual((await response.json())['state'],'starting')

    async def test_auto_restart_and_known_check_failure_are_errors_not_starting(self):
        h=await self.login()
        self.services.row={'mode':'automatic','active':'activating','sub':'auto-restart','result':'signal'}
        r=await self.client.get('/owner/voice',headers=h)
        self.assertEqual((await r.json())['state'],'error')
        self.services.row={'mode':'off','active':'inactive','runtime_check':{'state':'failed','reason':'illegal-instruction'}}
        r=await self.client.get('/owner/voice',headers=h);value=await r.json()
        self.assertEqual(value['runtime_check'],{'state':'failed','reason':'illegal-instruction'})
        self.assertEqual(value['state'],'off')
        status,value=await self.post('/owner/voice/enable',{'password':'right','settings':SETTINGS,'token':TOKEN},h)
        self.assertEqual((status,value['error']),(409,'service_runtime_check_failed'))
        self.assertFalse(any(c['op']=='configure'for c in self.voice.calls))
        self.assertFalse(any(c['op']in ('mode','restart')for c in self.services.calls))

    async def test_manual_running_save_restarts_without_changing_startup_mode(self):
        h=await self.login();self.services.row={'mode':'manual','active':'active'}
        status,value=await self.post('/owner/voice/enable',{'password':'right','settings':SETTINGS},h)
        self.assertEqual(status,200,value);self.assertEqual(value['service']['mode'],'manual')
        self.assertTrue(any(c['op']=='restart'for c in self.services.calls))
        self.assertFalse(any(c['op']=='mode'for c in self.services.calls))
    async def test_running_voice_pauses_when_display_not_known_awake(self):
        h=await self.login();self.services.row={'mode':'automatic','active':'active'}
        ind=R.indicator_for(self.control);ind.awake=lambda:False
        r=await self.client.get('/owner/voice',headers=h);value=await r.json()
        self.assertEqual((value['state'],value['display_awake'],value['pause_reason']),('paused',False,'display_not_known_awake'))
        ind.awake=lambda:True
        r=await self.client.get('/owner/voice',headers=h);self.assertEqual((await r.json())['state'],'starting')

    async def test_routes_documented(self):
        r = await self.client.get('/openapi.json', headers=self.headers)
        paths = (await r.json())['paths']
        for path in ('/owner/voice', '/owner/voice/enable', '/owner/voice/disable'):
            self.assertIn(path, paths)

    async def test_native_uncertainty_is_visible_and_never_reported_armed(self):
        h = await self.login()
        self.services.row = {'mode': 'automatic', 'active': 'active'}
        ind = R.indicator_for(self.control)
        ind.awake = lambda: True
        ind.require_native_reconciliation()
        for phase, reason in (('reconciling', 'native_owner_unconfirmed'),
                              ('restoring', 'native_waiting_for_paint'),
                              ('quarantined', 'native_restore_timeout')):
            ind.native.phase, ind.native.reason = phase, reason
            ind.native.restoring_at = ind.clock()
            response = await self.client.get('/owner/voice', headers=h)
            value = await response.json()
            self.assertEqual(response.status, 200)
            self.assertEqual((value['state'], value['pause_reason']),
                             ('paused', 'native_display_unconfirmed'))
            self.assertEqual(value['display_owner']['phase'], phase)
            self.assertEqual(value['display_owner']['reason'], reason)
    async def test_logout_during_voice_preflight_prevents_late_configuration(self):
        import asyncio
        h=await self.login();entered=asyncio.Event();release=asyncio.Event();original=self.voice.request
        async def held(value):
            if value['op']=='status':entered.set();await release.wait()
            return await original(value)
        self.voice.request=held
        pending=asyncio.create_task(self.post('/owner/voice/enable',{'password':'right','settings':SETTINGS},h))
        await asyncio.wait_for(entered.wait(),2)
        self.assertEqual((await self.post('/owner/logout',{},h))[0],200);release.set()
        self.assertEqual((await pending)[0],401)
        self.assertFalse(any(x['op']=='configure'for x in self.voice.calls))
        self.assertFalse(any(x['op']in ('mode','restart')for x in self.services.calls))


if __name__ == '__main__':
    unittest.main()
