"""Runnable control service: synthetic passwords/keys and loopback only."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from aiohttp.test_utils import TestClient, TestServer

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'services/lumenos-control/server'
sys.path.insert(0,str(BASE))
import runtime as R

ORIGIN='https://mirror.test:8443'
class Auth:
    epoch='synthetic-account-1'
    calls=0
    async def check(self,password=None):
        self.calls+=1
        return self.epoch if password is None or password=='synthetic-password' else None


class IdleBackend:
    def __init__(self):self.idle=60;self.token='a'*64
    def entries(self):return {}
    async def request(self,v):
        if v['op']=='set-idle':
            self.idle=v['seconds'];self.token='b'*64
        return {'idleSleepSec':self.idle,'token':self.token,'error':None,'service':{'id':'dim','active':'active','mode':'automatic','available':True}}

class Runtime(unittest.IsolatedAsyncioTestCase):
    async def test_passive_status_does_not_extend_idle_session(self):
        owner=await self.login();row=next(iter(self.service.sessions.values()));seen=row['seen'];self.now+=100
        resp,_=await self.request('GET','/owner/state',headers=dict(owner,**{'X-Lumenos-Passive':'1'}))
        self.assertEqual(resp.status,200);self.assertEqual(row['seen'],seen)
        self.now=seen+R.OWNER_IDLE_SECONDS+1
        resp,_=await self.request('GET','/owner/state',headers=dict(owner,**{'X-Lumenos-Passive':'1'}));self.assertEqual(resp.status,401)
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.now=1000.;self.auth=Auth()
        self.service=R.Control(Path(self.tmp.name),clock=lambda:self.now,utc=lambda:2000000000.,auth=self.auth)
        self.idle=IdleBackend()
        self.client=TestClient(TestServer(R.create_app(self.service,origin=ORIGIN,networks=['127.0.0.0/8'],service_client=self.idle)))
        await self.client.start_server()
        self.host={'Host':'mirror.test:8443','Origin':ORIGIN}
    async def asyncTearDown(self):
        await self.client.close();self.service.close();self.tmp.cleanup()
    async def request(self,method,path,data=None,headers=None):
        resp=await self.client.request(method,path,json=data,headers=headers or {'Host':'mirror.test:8443'})
        return resp,await resp.json()
    async def login(self):
        resp,body=await self.request('POST','/owner/login',{'password':'synthetic-password'},self.host)
        self.assertEqual(resp.status,200)
        return {**self.host,'Cookie':resp.headers['Set-Cookie'].split(';')[0],'X-CSRF-Token':body['csrf']}
    async def key(self,scopes=None,name='sample-agent'):
        owner=await self.login()
        resp,body=await self.request('POST','/owner/keys',{'name':name,'scopes':scopes or ['cards:write','state:read'],
             'expires_at':None,'password':'synthetic-password'},owner)
        self.assertEqual(resp.status,201,body)
        return body,{'Host':'mirror.test:8443','Authorization':'Bearer '+body['key'],'Idempotency-Key':'sample-request'}
    def message(self,**kw):
        return {'schema':1,'id':'headlines','type':'list','title':'Sample headlines',
                'content':{'items':[{'title':'Sample title','link':'https://example.org/story'}]},**kw}
    async def test_no_default_key_owner_csrf_origin_and_host_are_separate(self):
        resp,_=await self.request('GET','/v1/state');self.assertEqual(resp.status,401)
        resp,_=await self.request('POST','/owner/login',{'password':'synthetic-password'});self.assertEqual(resp.status,403)
        resp,_=await self.request('POST','/owner/login',{'password':'synthetic-password'},dict(self.host,Host='evil.test'));self.assertEqual(resp.status,403)
        owner=await self.login();owner.pop('X-CSRF-Token')
        resp,_=await self.request('POST','/owner/keys',{},owner);self.assertEqual(resp.status,403)
    async def test_typed_show_idempotency_namespaces_and_expiry(self):
        _,headers=await self.key();value=self.message(ttl_s=5)
        resp,first=await self.request('POST','/v1/show',value,headers);self.assertEqual(resp.status,201,first)
        self.now+=2
        resp,again=await self.request('POST','/v1/show',value,headers);self.assertEqual(first,again)
        self.assertLessEqual(self.service.frame(self.service.kiosk_principal)['entries'][0]['remaining_ms'],3000)
        resp,_=await self.request('POST','/v1/show',self.message(title='Changed'),headers);self.assertEqual(resp.status,409)
        self.now+=4;self.assertEqual(self.service.frame(self.service.kiosk_principal)['entries'],[])
    async def test_revoke_persists_and_removes_published_messages(self):
        key,headers=await self.key();await self.request('POST','/v1/show',self.message(),headers)
        owner=await self.login();resp,_=await self.request('DELETE','/owner/keys/'+key['id'],{'password':'synthetic-password'},owner)
        self.assertEqual(resp.status,200);self.assertEqual(self.service.frame(self.service.kiosk_principal)['entries'],[])
        resp,_=await self.request('GET','/v1/state',headers=headers);self.assertEqual(resp.status,401)
        self.service.close();self.service=R.Control(Path(self.tmp.name),clock=lambda:self.now,utc=lambda:2000000000.,auth=self.auth)
        self.assertIsNone(self.service.tokens.lookup(key['key'],2000000000.))
        self.assertNotIn(key['key'],(Path(self.tmp.name)/'control.sqlite').read_bytes().decode('latin1'))
    async def test_scope_and_other_key_cannot_clear_card(self):
        _,one=await self.key();_,two=await self.key(name='other-agent')
        await self.request('POST','/v1/show',self.message(),one)
        resp,_=await self.request('DELETE','/v1/show/headlines',headers=two);self.assertEqual(resp.status,200)
        self.assertEqual(len(self.service.frame(self.service.kiosk_principal)['entries']),1)
        _,read=await self.key(['state:read'],'reader')
        resp,_=await self.request('POST','/v1/show',self.message(),read);self.assertEqual(resp.status,403)
    async def test_invalid_content_never_publishes_and_cannot_fetch_urls(self):
        _,headers=await self.key()
        for value in [self.message(html='<script>x</script>'),self.message(type='image',content={'url':'http://127.0.0.1/'}),
                      self.message(type='table',content={'columns':['a','b'],'rows':[['a']]}),self.message(schema=True)]:
            resp,_=await self.request('POST','/v1/show',value,headers);self.assertEqual(resp.status,400)
        self.assertEqual(self.service.frame(self.service.kiosk_principal)['entries'],[])
    async def test_owner_dismissal_cannot_be_replayed_and_feed_is_not_lan_accessible(self):
        _,headers=await self.key();await self.request('POST','/v1/show',self.message(),headers)
        frame=self.service.frame(self.service.kiosk_principal);row=frame['entries'][0]
        self.service.dismiss(self.service.kiosk_principal,row['publisher'],row['message']['id'],row['revision'])
        await self.request('POST','/v1/show',self.message(),headers)
        self.assertEqual(self.service.frame(self.service.kiosk_principal)['entries'],[])
        resp,_=await self.request('GET','/internal/display',headers=headers);self.assertEqual(resp.status,404)
    async def test_account_change_expires_session_and_sensitive_key_creation_needs_password(self):
        owner=await self.login();self.auth.epoch='changed'
        resp,_=await self.request('GET','/owner/state',headers=owner);self.assertEqual(resp.status,401)
        owner=await self.login()
        resp,_=await self.request('POST','/owner/keys',{'name':'x','scopes':['cards:write'],'expires_at':None,'password':'wrong'},owner)
        self.assertEqual(resp.status,401)
    async def test_notify_clear_state_and_settings_revision(self):
        _,headers=await self.key()
        msg={'schema':1,'id':'notice','type':'notify','content':{'text':'Sample notice'}}
        resp,_=await self.request('POST','/v1/notify',msg,headers);self.assertEqual(resp.status,201)
        resp,state=await self.request('GET','/v1/state',headers=headers)
        self.assertEqual(resp.status,200);self.assertFalse(state['capabilities']['audio'])
        self.assertNotIn('camera',state);self.assertNotIn('messages',state)
        resp,_=await self.request('POST','/v1/clear',{},dict(headers,**{'Idempotency-Key':'clear-request'}));self.assertEqual(resp.status,200)
        owner=await self.login()
        resp,saved=await self.request('PUT','/owner/settings',{'revision':0,'settings':{'units':'C','idleSleepSec':120}},owner)
        self.assertEqual(resp.status,200);self.assertEqual(saved['idle_apply'],{'state':'applied'});self.assertEqual(self.idle.idle,120)
        resp,applied=await self.request('GET','/owner/display',headers=owner)
        self.assertEqual(resp.status,200);self.assertEqual(applied['idleSleepSec'],120);self.assertEqual(applied['requested_idle'],120)
        resp,_=await self.request('PUT','/owner/settings',{'revision':0,'settings':{'units':'F','idleSleepSec':60}},owner)
        self.assertEqual(resp.status,409)

    async def test_idle_write_failure_is_reported_without_claiming_applied(self):
        owner=await self.login()
        original=self.idle.request
        async def fail(value):
            if value['op']=='set-idle':raise OSError('synthetic unavailable')
            return await original(value)
        self.idle.request=fail
        resp,result=await self.request('PUT','/owner/settings',{'revision':0,'settings':{'units':'C','idleSleepSec':120}},owner)
        self.assertEqual(resp.status,200);self.assertEqual(result['idle_apply'],{'state':'unconfirmed'})
        resp,value=await self.request('GET','/owner/display',headers=owner)
        self.assertEqual(value['requested_idle'],120);self.assertEqual(value['idleSleepSec'],60)

    async def test_owner_observations_are_shared_evidence_not_settings(self):
        owner=await self.login();R.indicator_for(self.service).awake=lambda:False
        resp,value=await self.request('GET','/owner/state',headers=owner)
        self.assertEqual(resp.status,200);self.assertIs(value['display_awake'],False)
        self.assertIn(value['presence']['status'],('fresh','stale','unavailable'))
        R.indicator_for(self.service).awake=lambda:True
        resp,value=await self.request('GET','/owner/display',headers=owner)
        self.assertIs(value['display_awake'],True);self.assertIn('presence',value)

    async def test_oversize_duplicate_json_proxy_origin_and_rate_are_refused(self):
        _,headers=await self.key()
        for extra in ({'Origin':'https://evil.test'},{'X-Forwarded-For':'127.0.0.1'}):
            resp,_=await self.request('GET','/v1/state',headers=dict(headers,**extra));self.assertEqual(resp.status,403)
        resp=await self.client.post('/v1/show',data=b'{"schema":1,"schema":1}',headers=dict(headers,**{'Content-Type':'application/json'}))
        self.assertEqual(resp.status,400)
        resp=await self.client.post('/v1/show',data=b'x'*65537,headers=dict(headers,**{'Content-Type':'application/json'}))
        self.assertEqual(resp.status,413)
        statuses=[]
        for _ in range(32):
            resp,_=await self.request('GET','/v1/state',headers=headers);statuses.append(resp.status)
        self.assertIn(429,statuses)

    async def test_clock_rollback_refuses_and_audit_failure_does_not_publish(self):
        original=self.service.tokens.audit
        def fail(*_):raise OSError('synthetic disk full')
        key,_=await self.key();self.service.tokens.audit=fail
        with self.assertRaises(OSError):self.service.action(key['id'],'disk-full','show',self.message())
        self.assertEqual(self.service.frame(self.service.kiosk_principal)['entries'],[])
        self.service.tokens.audit=original;self.service._utc=lambda:1000000000.
        with self.assertRaises(R.Refused):self.service.utc()

    async def test_logout_during_slow_account_check_cannot_authorize_late_mutation(self):
        import asyncio
        from types import SimpleNamespace
        owner=await self.login();token=owner['Cookie'].split('=',1)[1]
        entered=asyncio.Event();release=asyncio.Event()
        async def blocked(password=None):entered.set();await release.wait();return 'synthetic-account-1'
        self.auth.check=blocked
        request=SimpleNamespace(cookies={R.COOKIE:token},headers=owner,app={R.ORIGIN:ORIGIN})
        pending=asyncio.create_task(self.service.owner(request,True))
        await entered.wait();self.service.sessions.clear();release.set()
        with self.assertRaises(R.Refused)as cm:await pending
        self.assertEqual(cm.exception.status,401)

    async def test_logout_revokes_without_pam_but_keeps_origin_and_csrf(self):
        owner=await self.login();resumed={'Host':'mirror.test:8443','Cookie':owner['Cookie'],'Sec-Fetch-Site':'same-origin'}
        async def unavailable(password=None):raise OSError('synthetic PAM outage')
        self.auth.check=unavailable
        resp,_=await self.request('GET','/owner/state',headers=resumed);self.assertEqual(resp.status,503)
        for bad in (dict(owner,Origin='https://wrong.test'),{k:v for k,v in owner.items()if k!='X-CSRF-Token'},dict(owner,**{'X-CSRF-Token':'0'*64})):
            resp,body=await self.request('POST','/owner/logout',{},bad);self.assertEqual((resp.status,body['error']),(403,'csrf_required'))
        resp,_=await self.request('POST','/owner/logout',{},owner);self.assertEqual(resp.status,200)
        cleared=resp.headers['Set-Cookie']
        for part in ('Max-Age=0','Secure','HttpOnly','SameSite=Strict','Path=/'):self.assertIn(part,cleared)
        self.assertEqual(self.service.sessions,{})
        resp,body=await self.request('POST','/owner/logout',{},owner);self.assertEqual((resp.status,body['error']),(401,'owner_login_required'))
        self.auth.check=Auth.check.__get__(self.auth)
        resp,_=await self.request('GET','/owner/state',headers=resumed);self.assertEqual(resp.status,401)
    async def test_four_text_scale_presets_persist_but_arbitrary_scales_refuse(self):
        owner=await self.login();revision=0
        for scale in (.85,1.,1.25,1.5):
            resp,_=await self.request('PUT','/owner/settings',{'revision':revision,'settings':{'units':'C','idleSleepSec':60,'textScale':scale}},owner)
            self.assertEqual(resp.status,200);revision+=1
            _,state=await self.request('GET','/owner/state',headers=owner);self.assertEqual(state['settings']['textScale'],scale)
        for scale in (.5,2,True,'large'):
            resp,_=await self.request('PUT','/owner/settings',{'revision':revision,'settings':{'units':'C','idleSleepSec':60,'textScale':scale}},owner)
            self.assertEqual(resp.status,400)
    async def test_http_login_peer_budgets_are_independent_and_health_survives_clock_loss(self):
        import aiohttp
        async def immediate(_):pass
        self.service.sleep=immediate
        for _ in range(4):
            resp,_=await self.request('POST','/owner/login',{'password':'wrong'},self.host)
            self.assertEqual(resp.status,401)
        resp,_=await self.request('POST','/owner/login',{'password':'synthetic-password'},self.host)
        self.assertEqual(resp.status,429)
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(local_addr=('127.0.0.2',0)))as other:
            async with other.post(self.client.make_url('/owner/login'),json={'password':'synthetic-password'},headers=self.host)as response:
                self.assertEqual(response.status,200,await response.text())
        self.service._utc=lambda:0.
        resp,value=await self.request('GET','/health')
        self.assertEqual(resp.status,200);self.assertEqual(value['clock'],'waiting_for_time_sync')
        async with self.client.get('/',headers={'Host':'mirror.test:8443'})as response:self.assertEqual(response.status,200)
    async def test_valid_owner_cookie_uses_root_issued_lane_without_disclosing_permit(self):
        ticket='a'*64
        class RootLike:
            blocked=False
            async def check(self,password=None):return 'synthetic-account-1'
            async def authenticate(self,password,priority):
                if self.blocked and priority!=ticket:raise R.Refused(429,'authentication_backoff')
                return {'ok':True,'epoch':'synthetic-account-1','ticket':ticket}if password=='synthetic-password'else {'ok':False}
        root=RootLike();self.service.auth=root;owner=await self.login();root.blocked=True
        resp,_=await self.request('POST','/owner/login',{'password':'synthetic-password'},self.host)
        self.assertEqual(resp.status,429)
        resp,body=await self.request('POST','/owner/login',{'password':'synthetic-password'},owner)
        self.assertEqual(resp.status,200);self.assertNotIn(ticket,str(body))
        owner={**self.host,'Cookie':resp.headers['Set-Cookie'].split(';')[0],'X-CSRF-Token':body['csrf']}
        resp,body=await self.request('POST','/owner/keys',{'name':'sample','scopes':['cards:write'],'expires_at':None,'password':'synthetic-password'},owner)
        self.assertEqual(resp.status,201,body);self.assertNotIn(ticket,str(body))
    async def test_public_skill_is_canonical_secret_free_and_host_checked(self):
        response=await self.client.get('/agent/skill.md',headers={'Host':'mirror.test:8443'})
        self.assertEqual(response.status,200)
        self.assertTrue(response.headers['Content-Type'].startswith('text/markdown'))
        self.assertIn('charset=utf-8',response.headers['Content-Type'])
        text=await response.text()
        self.assertEqual(text,(ROOT/'agents/skills/lumenos-mirror/SKILL.md').read_text())
        self.assertNotIn('192.168.',text)
        response=await self.client.get('/agent/skill.md',headers={'Host':'wrong.test'})
        self.assertEqual(response.status,403)
        response=await self.client.get('/agent/',headers={'Host':'mirror.test:8443'})
        self.assertEqual(response.status,200);self.assertIn('/agent/skill.md',await response.text())
        _,headers=await self.key()
        response,value=await self.request('GET','/v1/state',headers=headers)
        self.assertEqual(value['docs']['skill'],ORIGIN+'/agent/skill.md')
    async def test_session_resume_recovers_csrf_only_on_same_origin_and_still_reauths_keys(self):
        owner=await self.login();cookie=owner['Cookie'];old_csrf=owner['X-CSRF-Token']
        for headers in ({'Host':'mirror.test:8443','Cookie':cookie},dict(owner,Origin='https://wrong.test'),{'Host':'mirror.test:8443','Cookie':cookie,'Sec-Fetch-Site':'cross-site'}):
            resp,_=await self.request('GET','/owner/state',headers=headers);self.assertEqual(resp.status,403)
        resumed={'Host':'mirror.test:8443','Cookie':cookie,'Sec-Fetch-Site':'same-origin'}
        resp,state=await self.request('GET','/owner/state',headers=resumed)
        self.assertEqual(resp.status,200);self.assertEqual(state['csrf'],old_csrf)
        self.assertEqual(resp.headers['Cache-Control'],'no-store')
        self.assertNotIn('auth_ticket',state)
        owner['X-CSRF-Token']=state['csrf']
        resp,_=await self.request('POST','/owner/keys',{'name':'sample','scopes':['cards:write'],'expires_at':None,'password':'wrong'},owner)
        self.assertEqual(resp.status,401)
        resp,_=await self.request('POST','/owner/logout',{},owner);self.assertEqual(resp.status,200)
        resp,_=await self.request('GET','/owner/state',headers=resumed);self.assertEqual(resp.status,401)
    async def test_home_session_idle_absolute_and_account_policy_limits(self):
        owner=await self.login();self.now+=11*3600
        resp,_=await self.request('GET','/owner/state',headers=owner);self.assertEqual(resp.status,200)
        self.now+=12*3600+1
        resp,_=await self.request('GET','/owner/state',headers=owner);self.assertEqual(resp.status,401)
        owner=await self.login()
        for _ in range(3):
            self.now+=8*3600
            resp,_=await self.request('GET','/owner/state',headers=owner)
        self.assertEqual(resp.status,401)
        owner=await self.login();self.auth.epoch='changed-account'
        resp,_=await self.request('GET','/owner/state',headers=owner);self.assertEqual(resp.status,401)
    async def test_font_notice_is_served_beside_the_font(self):
        response=await self.client.get('/manrope-OFL.txt',headers={'Host':'mirror.test:8443'})
        self.assertEqual(response.status,200);self.assertTrue(response.headers['Content-Type'].startswith('text/plain'))
        self.assertIn('The Manrope Project Authors',await response.text())
        doc=await (await self.client.get('/openapi.json',headers={'Host':'mirror.test:8443'})).json()
        self.assertIn('/manrope-OFL.txt',doc['paths'])
    async def test_public_openapi_is_host_checked_and_discoverable(self):
        response=await self.client.get('/openapi.json',headers={'Host':'mirror.test:8443'})
        self.assertEqual(response.status,200);doc=await response.json()
        self.assertEqual(doc['openapi'],'3.1.0');self.assertNotIn('192.168.',str(doc))
        response=await self.client.get('/openapi.json',headers={'Host':'wrong.test'})
        self.assertEqual(response.status,403)
        _,headers=await self.key()
        _,state=await self.request('GET','/v1/state',headers=headers)
        self.assertEqual(state['docs']['openapi'],ORIGIN+'/openapi.json')
    async def test_successful_login_evicts_oldest_session_but_wrong_password_does_not(self):
        async def immediate(_):pass
        self.service.sleep=immediate
        for i in range(16):self.service.sessions['old-'+str(i)]={'epoch':self.auth.epoch,'created':self.now-i,'seen':self.now-i,'auth_ticket':None}
        before=set(self.service.sessions)
        resp,_=await self.request('POST','/owner/login',{'password':'wrong'},self.host)
        self.assertEqual(resp.status,401);self.assertEqual(set(self.service.sessions),before)
        owner=await self.login();self.assertEqual(len(self.service.sessions),16)
        self.assertNotIn('old-15',self.service.sessions)
        self.assertIn('old-0',self.service.sessions)
        resp,_=await self.request('GET','/owner/state',headers=owner);self.assertEqual(resp.status,200)
    async def test_missing_skill_returns_explicit_unavailable(self):
        from unittest.mock import patch
        original=Path.read_bytes
        def read(path):
            if path.name in ('SKILL.md','skill.md'):raise FileNotFoundError('synthetic missing doc')
            return original(path)
        with patch.object(Path,'read_bytes',read):
            resp=await self.client.get('/agent/skill.md',headers={'Host':'mirror.test:8443'})
            self.assertEqual(resp.status,503);self.assertEqual((await resp.json())['error'],'documentation_unavailable')
