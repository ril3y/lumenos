"""Owner HTTP auth and service consent, all calls injected and no host systemd actions."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from aiohttp.test_utils import TestClient,TestServer
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server';sys.path.insert(0,str(BASE))
import runtime as R
class Auth:
    async def check(self,password=None):return 'synthetic-epoch'if password in (None,'synthetic-password')else None
class Services:
    def __init__(self):self.calls=[]
    def entries(self):return {p.stem:json.loads(p.read_text())for p in (BASE/'services').glob('*.json')}
    async def request(self,value):
        self.calls.append(value);row=self.entries()[value['id']]
        return {**row,'active':'inactive','mode':value.get('mode','off'),'available':True}
class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.now=1000.;self.backend=Services();self.origin='https://mirror.test:8443'
        self.control=R.Control(Path(self.tmp.name),auth=Auth(),clock=lambda:self.now,utc=lambda:2000000000.)
        self.client=TestClient(TestServer(R.create_app(self.control,origin=self.origin,networks=['127.0.0.0/8'],service_client=self.backend)));await self.client.start_server()
        self.headers={'Host':'mirror.test:8443','Origin':self.origin}
    async def asyncTearDown(self):await self.client.close();self.control.close();self.tmp.cleanup()
    async def req(self,method,path,body=None,headers=None):
        response=await self.client.request(method,path,json=body,headers=headers or self.headers);return response.status,await response.json()
    async def login(self):
        resp=await self.client.post('/owner/login',json={'password':'synthetic-password'},headers=self.headers);value=await resp.json()
        self.assertEqual(resp.status,200,value);return {**self.headers,'Cookie':resp.headers['Set-Cookie'].split(';')[0],'X-CSRF-Token':value['csrf']}
    async def test_agent_and_missing_cookie_cannot_read_or_control_services(self):
        for method,path,body in [('GET','/owner/services',None),('POST','/owner/services/presence-cam',{'action':'stop'})]:
            status,_=await self.req(method,path,body,{**self.headers,'Authorization':'Bearer synthetic-key'});self.assertEqual(status,401)
        self.assertEqual(self.backend.calls,[])
    async def test_csrf_origin_and_id_boundaries_never_reach_helper(self):
        headers=await self.login()
        for bad in ({k:v for k,v in headers.items()if k!='X-CSRF-Token'},{**headers,'Origin':'https://evil.test'}):
            status,_=await self.req('POST','/owner/services/presence-cam',{'mode':'automatic','password':'synthetic-password'},bad);self.assertEqual(status,403)
        status,_=await self.req('POST','/owner/services/control',{'action':'stop'},headers);self.assertEqual(status,404)
        status,_=await self.req('POST','/owner/services/presence-cam',{'action':'stop','unit':'sshd.service'},headers);self.assertEqual(status,400)
        self.assertEqual(self.backend.calls,[])
    async def test_camera_and_light_sensor_on_need_reauthentication_but_stop_off_do_not(self):
        headers=await self.login()
        for id in ('lightsensor','presence-cam'):
            status,_=await self.req('POST','/owner/services/'+id,{'mode':'automatic'},headers);self.assertEqual(status,401)
        status,_=await self.req('POST','/owner/services/presence-cam',{'mode':'automatic','password':'wrong'},headers);self.assertEqual(status,401)
        self.assertEqual(self.backend.calls,[])
        status,_=await self.req('POST','/owner/services/presence-cam',{'mode':'automatic','password':'synthetic-password'},headers);self.assertEqual(status,200)
        status,_=await self.req('POST','/owner/services/presence-cam',{'mode':'off'},headers);self.assertEqual(status,200)
        status,_=await self.req('POST','/owner/services/presence-cam',{'action':'stop'},headers);self.assertEqual(status,200)
        status,_=await self.req('POST','/owner/services/dim',{'mode':'automatic'},headers);self.assertEqual(status,200)
        rows=self.control.tokens.db.execute("SELECT event,subject FROM audit WHERE event LIKE 'service.%'").fetchall()
        self.assertTrue(rows);self.assertNotIn('synthetic-password',str(rows));self.assertNotIn('password',str(self.backend.calls))
    async def test_optional_wakeword_microphone_start_requires_password(self):
        entries=self.backend.entries();entries['wakeword']={**entries['presence-cam'],'id':'wakeword','unit':'lumenos-wakeword.service','uses':['microphone','network'],'requires':['wakeword-marker'],'conflicts':[]}
        self.backend.entries=lambda:entries;headers=await self.login()
        status,_=await self.req('POST','/owner/services/wakeword',{'mode':'automatic'},headers);self.assertEqual(status,401);self.assertEqual(self.backend.calls,[])
        status,_=await self.req('POST','/owner/services/wakeword',{'mode':'automatic','password':'synthetic-password'},headers);self.assertEqual(status,200)
    async def test_status_requires_same_origin_and_returns_each_registered_service(self):
        headers=await self.login();bad={k:v for k,v in headers.items()if k!='Origin'}
        status,_=await self.req('GET','/owner/services',headers=bad);self.assertEqual(status,403)
        status,value=await self.req('GET','/owner/services',headers=headers);self.assertEqual(status,200)
        self.assertEqual({r['id']for r in value['services']},{'dim','lightsensor','presence-cam','wakeword'})
    async def test_snapshot_route_uses_one_helper_request(self):
        calls=[]
        async def snapshot():calls.append('snapshot');return [{'id':'dim','active':'active','available':True}]
        self.backend.snapshot=snapshot
        headers=await self.login();status,value=await self.req('GET','/owner/services',headers=headers)
        self.assertEqual(status,200);self.assertEqual(value['services'][0]['active'],'active')
        self.assertEqual(calls,['snapshot']);self.assertEqual(self.backend.calls,[])

    async def test_available_static_files_and_service_routes_are_documented(self):
        status,value=await self.req('GET','/openapi.json');self.assertEqual(status,200)
        for path in ('/owner/services','/owner/services/{id}','/app.js','/app.css'):self.assertIn(path,value['paths'])
    async def test_logout_during_registry_read_cannot_start_an_unprotected_service(self):
        import asyncio,threading
        headers=await self.login();entered=threading.Event();release=threading.Event();original=self.backend.entries
        def held():entered.set();release.wait(3);return original()
        self.backend.entries=held
        pending=asyncio.create_task(self.req('POST','/owner/services/dim',{'mode':'automatic'},headers))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,2))
            self.assertEqual((await self.req('POST','/owner/logout',{},headers))[0],200)
        finally:release.set()
        self.assertEqual((await pending)[0],401);self.assertEqual(self.backend.calls,[])

if __name__=='__main__':unittest.main()
