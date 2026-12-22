"""Owner Updates routes with a fake root adapter; no actual updater/systemd/network."""
from pathlib import Path
import sys,tempfile,unittest
from aiohttp.test_utils import TestClient,TestServer
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'services/lumenos-control/server'))
import runtime as R
class Auth:
 async def check(self,password=None):return 'synthetic'if password in (None,'synthetic-password')else None
class Backend:
 def __init__(self):self.calls=[]
 async def request(self,op):self.calls.append(op);return {'ui':{'installed':'0.4.0-dev.1','available':'0.1.0','state':'up-to-date'},'os':{'qualified':False},'apps':[]}if op=='status'else {'job':{'id':'synthetic','phase':'queued'}}
class Routes(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.core=R.Control(Path(self.tmp.name),auth=Auth(),utc=lambda:2000000000.);self.backend=Backend();self.origin='https://mirror.test:8443'
  self.client=TestClient(TestServer(R.create_app(self.core,origin=self.origin,networks=['127.0.0.0/8'],update_client=self.backend)));await self.client.start_server();self.headers={'Host':'mirror.test:8443','Origin':self.origin}
 async def asyncTearDown(self):await self.client.close();self.core.close();self.tmp.cleanup()
 async def login(self):
  r=await self.client.post('/owner/login',headers=self.headers,json={'password':'synthetic-password'});v=await r.json();return {**self.headers,'Cookie':r.headers['Set-Cookie'].split(';')[0],'X-CSRF-Token':v['csrf']}
 async def test_owner_status_is_passive_and_check_install_return_queued(self):
  h=await self.login();r=await self.client.get('/owner/updates',headers=h);self.assertEqual(r.status,200);self.assertFalse((await r.json())['os']['qualified']);self.assertEqual(self.backend.calls,['status'])
  for action in ('check-now','install-now'):
   r=await self.client.post('/owner/updates/'+action,headers=h,json={});self.assertEqual(r.status,202);self.assertEqual((await r.json())['job']['phase'],'queued')
  self.assertEqual(self.backend.calls,['status','check','install'])
 async def test_agent_missing_csrf_wrong_origin_and_extra_args_do_not_reach_root(self):
  r=await self.client.get('/owner/updates',headers={**self.headers,'Authorization':'Bearer sample'});self.assertEqual(r.status,401)
  h=await self.login()
  for bad in ({k:v for k,v in h.items()if k!='X-CSRF-Token'},{**h,'Origin':'https://evil.test'}):
   r=await self.client.post('/owner/updates/install-now',headers=bad,json={});self.assertEqual(r.status,403)
  for body in ({'component':'os'},{'url':'https://example.test'},{'command':'rollback'}):
   r=await self.client.post('/owner/updates/install-now',headers=h,json=body);self.assertEqual(r.status,400)
  r=await self.client.post('/owner/updates/os-install',headers=h,json={});self.assertEqual(r.status,404);self.assertEqual(self.backend.calls,[])
 async def test_get_requires_same_origin_and_all_new_routes_are_documented(self):
  h=await self.login();bad={k:v for k,v in h.items()if k!='Origin'};r=await self.client.get('/owner/updates',headers=bad);self.assertEqual(r.status,403)
  r=await self.client.get('/openapi.json',headers=self.headers);paths=(await r.json())['paths']
  for path in ('/owner/updates','/owner/updates/check-now','/owner/updates/install-now','/updates.js','/updates.css'):self.assertIn(path,paths)
if __name__=='__main__':unittest.main()
