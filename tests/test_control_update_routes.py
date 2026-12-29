"""Owner Updates routes with a fake root adapter; no actual updater/systemd/network."""
from pathlib import Path
import copy,sys,tempfile,unittest
from aiohttp.test_utils import TestClient,TestServer
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'services/lumenos-control/server'))
import runtime as R
class Auth:
 async def check(self,password=None):return 'synthetic'if password in (None,'synthetic-password')else None
STATUS={'ui':{'installed':'0.4.0-dev.1','available':'0.1.0','state':'up-to-date','progress':None},
 'os':{'layout':'ab-1','admitted':True,'hardware_qualified':False,'reason':None,'state':'stale','progress':{'phase':'downloading','stale':True,'this_boot':False,'notes':{'title':'<b>x</b>','items':[]}}},'apps':[]}
SETTINGS={'schema':1,'automatic':{'revision':0,'components':{'ui':{'auto_install':False,'install_hours':'02-05'},'os':{'auto_install':False,'install_hours':'02-05'}}},
 'developer':{'schema':1,'revision':0,'enabled':False,'components':{'ui':None,'os':None}},'fingerprints':{'ui':None,'os':None},'installed_origin':{'ui':None,'os':None}}
class Backend:
 def __init__(self):self.calls=[];self.refuse=None
 async def request(self,op,value=None):
  self.calls.append(op if value is None else (op,value))
  if self.refuse and op!='status':raise ValueError(self.refuse)
  if op.startswith('settings'):return copy.deepcopy(SETTINGS)
  return copy.deepcopy(STATUS)if op=='status'else {'job':{'id':'synthetic','op':op,'phase':'queued'}}
class Routes(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.core=R.Control(Path(self.tmp.name),auth=Auth(),utc=lambda:2000000000.);self.backend=Backend();self.origin='https://mirror.test:8443'
  self.client=TestClient(TestServer(R.create_app(self.core,origin=self.origin,networks=['127.0.0.0/8'],update_client=self.backend)));await self.client.start_server();self.headers={'Host':'mirror.test:8443','Origin':self.origin}
 async def asyncTearDown(self):await self.client.close();self.core.close();self.tmp.cleanup()
 async def login(self):
  r=await self.client.post('/owner/login',headers=self.headers,json={'password':'synthetic-password'});v=await r.json();return {**self.headers,'Cookie':r.headers['Set-Cookie'].split(';')[0],'X-CSRF-Token':v['csrf']}
 async def post(self,h,path,body):
  r=await self.client.post('/owner/updates/'+path,headers=h,json=body);return r.status,(await r.json())
 async def test_settings_reads_are_owner_only_no_store_and_do_not_start_a_job(self):
  r=await self.client.get('/owner/updates/settings',headers=self.headers);self.assertEqual(r.status,401)
  h=await self.login();r=await self.client.get('/owner/updates/settings',headers=h)
  self.assertEqual(r.status,200);self.assertEqual(await r.json(),SETTINGS)
  self.assertEqual(r.headers['Cache-Control'],'no-store');self.assertEqual(self.backend.calls,['settings'])
 async def test_settings_writes_need_fresh_password_and_forward_no_password_or_command(self):
  h=await self.login()
  for path,op,value in (
   ('automatic','settings-automatic',{'expected_revision':0,'components':SETTINGS['automatic']['components']}),
   ('developer','settings-developer',{'expected_revision':0,'enabled':False,'components':{'ui':None,'os':None}})):
   status,_=await self.post(h,path,value);self.assertEqual(status,400)
   status,_=await self.post(h,path,dict(value,password='wrong'));self.assertEqual(status,401)
   status,_=await self.post(h,path,dict(value,password='synthetic-password',command='apply'));self.assertEqual(status,400)
   status,result=await self.post(h,path,dict(value,password='synthetic-password'))
   self.assertEqual((status,result),(200,SETTINGS));self.assertEqual(self.backend.calls[-1],(op,value))
 async def test_settings_conflict_and_busy_are_honest_refusals(self):
  h=await self.login();value={'password':'synthetic-password','expected_revision':0,'components':SETTINGS['automatic']['components']}
  for error,status in (('update_settings_conflict',409),('update_busy',409),('update_developer_manual_only',422)):
   self.backend.refuse=error
   response,result=await self.post(h,'automatic',value)
   self.assertEqual((response,result['error']),(status,error))
  bad={k:v for k,v in h.items()if k!='X-CSRF-Token'}
  response,_=await self.post(bad,'automatic',value);self.assertEqual(response,403)
 async def test_status_is_a_passive_passthrough(self):
  h=await self.login();r=await self.client.get('/owner/updates',headers=h);self.assertEqual(r.status,200);self.assertEqual(await r.json(),STATUS,'stale and layout facts reach the page unchanged')
  self.assertEqual(r.headers['Cache-Control'],'no-store');self.assertEqual(self.backend.calls,['status'])
 async def test_checks_take_an_empty_body_and_map_to_fixed_ops(self):
  h=await self.login()
  for path,op in (('check-now','check'),('os/check-now','os-check')):
   status,v=await self.post(h,path,{});self.assertEqual((status,v['job']['op'],v['job']['phase']),(202,op,'queued'))
   status,v=await self.post(h,path,{'password':'synthetic-password'});self.assertEqual((status,v['error']),(400,'update_fields_invalid'))
  self.assertEqual(self.backend.calls,['check','os-check'])
 async def test_installs_need_the_password_and_nothing_else(self):
  h=await self.login()
  for path,op in (('install-now','install'),('os/install-now','os-install')):
   status,v=await self.post(h,path,{});self.assertEqual((status,v['error']),(401,'update_password_required'))
   status,v=await self.post(h,path,{'password':'wrong'});self.assertEqual((status,v['error']),(401,'login_failed'))
   for extra in ({'component':'os'},{'url':'https://example.test'},{'command':'rollback'},{'unit':'reboot.target'},{'channel':'beta'}):
    status,v=await self.post(h,path,{'password':'synthetic-password',**extra});self.assertEqual(status,400)
   status,v=await self.post(h,path,{'password':'synthetic-password'});self.assertEqual((status,v['job']['op']),(202,op))
  self.assertEqual(self.backend.calls,['install','os-install'])
 async def test_agent_missing_csrf_and_wrong_origin_never_reach_root(self):
  r=await self.client.get('/owner/updates',headers={**self.headers,'Authorization':'Bearer sample'});self.assertEqual(r.status,401)
  h=await self.login()
  for path in ('check-now','install-now','os/check-now','os/install-now'):
   for bad in ({k:v for k,v in h.items()if k!='X-CSRF-Token'},{**h,'Origin':'https://evil.test'},{**h,'X-CSRF-Token':'0'*64}):
    status,_=await self.post(bad,path,{'password':'synthetic-password'}if 'install'in path else {});self.assertEqual(status,403,path)
   r=await self.client.post('/owner/updates/'+path,headers={**self.headers,'Authorization':'Bearer sample'},json={});self.assertEqual(r.status,401)
  for path in ('os-install','os/apply','os/rollback','rollback'):
   r=await self.client.post('/owner/updates/'+path,headers=h,json={});self.assertEqual(r.status,404)
  self.assertEqual(self.backend.calls,[])
 async def test_root_refusals_are_mapped_and_never_echo_raw_errors(self):
  h=await self.login()
  for code,status in (('update_layout_not_admitted',409),('update_busy',409),('update_not_available',409),('update_rate_limited',429),('update_status_unavailable',503),('/etc/shadow: denied',503)):
   self.backend.refuse=code;got,v=await self.post(h,'os/install-now',{'password':'synthetic-password'})
   self.assertEqual((got,v['error']),(status,code if code.startswith('update_')else 'update_unavailable'))
 async def test_request_rate_is_bounded(self):
  h=await self.login();codes=[(await self.post(h,'os/check-now',{}))[0]for _ in range(7)];self.assertEqual(codes,[202]*6+[429])
 async def test_get_requires_same_origin_and_all_new_routes_are_documented(self):
  h=await self.login();bad={k:v for k,v in h.items()if k!='Origin'};r=await self.client.get('/owner/updates',headers=bad);self.assertEqual(r.status,403)
  r=await self.client.get('/openapi.json',headers=self.headers);spec=await r.json();paths=spec['paths']
  for path in ('/owner/updates','/owner/updates/check-now','/owner/updates/install-now','/owner/updates/os/check-now','/owner/updates/os/install-now','/app.js','/app.css'):self.assertIn(path,paths)
  for path in ('/owner/updates/install-now','/owner/updates/os/install-now'):self.assertEqual(paths[path]['post']['requestBody']['content']['application/json']['schema'],{'$ref':'#/components/schemas/Login'})
  text=str(paths['/owner/updates'])
  self.assertNotIn('no OS apply route',text);self.assertIn('ab-1',text)
if __name__=='__main__':unittest.main()
