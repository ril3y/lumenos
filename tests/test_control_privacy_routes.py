"""Privacy ownership/CSRF/consent checks, injected helper; no sensor or systemd access."""
import importlib.util,json,sys,tempfile,unittest
from pathlib import Path
from unittest import mock
from aiohttp.test_utils import TestClient,TestServer
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server';sys.path.insert(0,str(BASE));import runtime as R
class Auth:
 async def check(self,password=None):return 'epoch'if password in (None,'right')else None
class Backend:
 def __init__(self):self.calls=[]
 async def request(self,v):self.calls.append(v);return {'camera':{'allowed':False},'microphone':{'allowed':False}}
class Routes(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.backend=Backend();self.control=R.Control(Path(self.tmp.name),auth=Auth(),clock=lambda:1000.,utc=lambda:2000000000.);self.origin='https://mirror.test:8443';self.headers={'Host':'mirror.test:8443','Origin':self.origin};self.client=TestClient(TestServer(R.create_app(self.control,origin=self.origin,networks=['127.0.0.0/8'],privacy_client=self.backend)));await self.client.start_server()
 async def asyncTearDown(self):await self.client.close();self.control.close();self.tmp.cleanup()
 async def login(self):
  r=await self.client.post('/owner/login',json={'password':'right'},headers=self.headers);v=await r.json();self.assertEqual(r.status,200);return {**self.headers,'Cookie':r.headers['Set-Cookie'].split(';')[0],'X-CSRF-Token':v['csrf']}
 async def req(self,path,body,headers):
  r=await self.client.post(path,json=body,headers=headers);return r.status,await r.json()
 async def test_agents_and_missing_session_cannot_access_privacy(self):
  for method,path,body in [('GET','/owner/privacy',None),('POST','/owner/privacy/camera',{'allowed':False}),('POST','/owner/privacy/microphone/test',{})]:
   r=await self.client.request(method,path,json=body,headers={**self.headers,'Authorization':'Bearer a-key'});self.assertEqual(r.status,401)
  self.assertEqual(self.backend.calls,[])
 async def test_off_needs_no_password_on_needs_reauth_and_no_secret_enters_helper(self):
  h=await self.login()
  for sensor in ('camera','microphone'):
   status,_=await self.req('/owner/privacy/'+sensor,{'allowed':True},h);self.assertEqual(status,401)
   status,_=await self.req('/owner/privacy/'+sensor,{'allowed':True,'password':'wrong'},h);self.assertEqual(status,401)
   status,_=await self.req('/owner/privacy/'+sensor,{'allowed':True,'password':'right'},h);self.assertEqual(status,200)
   status,_=await self.req('/owner/privacy/'+sensor,{'allowed':False},h);self.assertEqual(status,200)
  self.assertNotIn('password',str(self.backend.calls));self.assertNotIn('right',str(self.control.tokens.db.execute('SELECT * FROM audit').fetchall()))
 async def test_csrf_origin_field_and_sensor_boundaries(self):
  h=await self.login()
  for bad in ({k:v for k,v in h.items()if k!='X-CSRF-Token'},{**h,'Origin':'https://evil.test'}):
   status,_=await self.req('/owner/privacy/camera',{'allowed':False},bad);self.assertEqual(status,403)
  for path,v,want in [('/owner/privacy/ssh',{'allowed':False},404),('/owner/privacy/camera',{'allowed':1},400),('/owner/privacy/camera',{'allowed':False,'unit':'sshd.service'},400),('/owner/privacy/microphone/gain',{'percent':True},400),('/owner/privacy/microphone/gain',{'percent':101},400),('/owner/privacy/microphone/test',{'device':'hw:0'},400)]:
   status,_=await self.req(path,v,h);self.assertEqual(status,want)
  self.assertEqual(self.backend.calls,[])
 async def test_reads_same_origin_and_mutations_use_fixed_ops(self):
  h=await self.login();r=await self.client.get('/owner/privacy',headers={k:v for k,v in h.items()if k!='Origin'});self.assertEqual(r.status,403)
  r=await self.client.get('/owner/privacy',headers=h);self.assertEqual(r.status,200)
  status,_=await self.req('/owner/privacy/microphone/gain',{'percent':42},h);self.assertEqual(status,200)
  status,_=await self.req('/owner/privacy/microphone/test',{},h);self.assertEqual(status,200);self.assertEqual(self.backend.calls,[{'op':'status'},{'op':'gain','percent':42},{'op':'meter'}])
 async def test_routes_documented(self):
  r=await self.client.get('/openapi.json',headers=self.headers);v=await r.json()
  for path in ('/owner/privacy','/owner/privacy/{sensor}','/owner/privacy/microphone/test','/owner/privacy/microphone/gain','/privacy.js','/privacy.css'):self.assertIn(path,v['paths'])
 async def test_web_audit_failure_still_calls_off_but_refuses_on(self):
  h=await self.login()
  with mock.patch.object(self.control.tokens,'audit',side_effect=OSError('full')):
   status,value=await self.req('/owner/privacy/camera',{'allowed':False},h);self.assertEqual((status,value['error']),(503,'privacy_audit_unavailable'))
   self.assertEqual(self.backend.calls,[{'op':'set','sensor':'camera','allowed':False}]);self.backend.calls.clear()
   status,value=await self.req('/owner/privacy/camera',{'allowed':True,'password':'right'},h);self.assertEqual((status,value['error']),(503,'privacy_audit_unavailable'));self.assertEqual(self.backend.calls,[])
 async def test_live_cookie_can_block_when_pam_is_down_but_cannot_allow(self):
  h=await self.login()
  with mock.patch.object(self.control.auth,'check',side_effect=OSError('PAM offline')):
   status,_=await self.req('/owner/privacy/camera',{'allowed':False},h);self.assertEqual(status,200)
   self.assertEqual(self.backend.calls,[{'op':'set','sensor':'camera','allowed':False}]);self.backend.calls.clear()
   status,_=await self.req('/owner/privacy/camera',{'allowed':True,'password':'right'},h);self.assertEqual(status,503);self.assertEqual(self.backend.calls,[])
if __name__=='__main__':unittest.main()
