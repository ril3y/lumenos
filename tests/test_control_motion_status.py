"""Owner motion evidence: service state is distinct from root sensor freshness."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from aiohttp.test_utils import TestClient,TestServer
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
sys.path.insert(0,str(BASE));import runtime as R

class Auth:
    async def check(self,password=None):return 'synthetic'if password in (None,'synthetic')else None
class Services:
    def entries(self):return {p.stem:json.loads(p.read_text())for p in (BASE/'services').glob('*.json')}
    async def request(self,value):
        return {**self.entries()['presence-cam'],'mode':'automatic','active':'active','sub':'running','available':True,'enabled':'enabled','requires_ok':True,'inconsistent':False,'privacy_blocked':[]}

class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.control=R.Control(Path(self.temp.name),auth=Auth(),utc=lambda:2000000000.)
        self.client=TestClient(TestServer(R.create_app(self.control,origin='https://mirror.test:8443',networks=['127.0.0.0/8'],service_client=Services(),motion_reader=lambda:{'status':'fresh','reading_age_s':.1,'motion_age_s':3.})))
        await self.client.start_server();self.headers={'Host':'mirror.test:8443','Origin':'https://mirror.test:8443'}
    async def asyncTearDown(self):await self.client.close();self.control.close();self.temp.cleanup()
    async def test_owner_read_uses_service_and_sensor_truth_and_no_cache(self):
        response=await self.client.get('/owner/services/presence-cam/observations',headers=self.headers);self.assertEqual(response.status,401)
        response=await self.client.post('/owner/login',json={'password':'synthetic'},headers=self.headers)
        headers=dict(self.headers,Cookie=response.headers['Set-Cookie'].split(';')[0])
        response=await self.client.get('/owner/services/presence-cam/observations',headers=headers)
        self.assertEqual(response.status,200);value=await response.json()
        self.assertEqual(value['service']['active'],'active');self.assertEqual(value['presence']['status'],'fresh')
        self.assertEqual(value['presence']['motion_age_s'],3.)
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        headers.pop('Origin');response=await self.client.get('/owner/services/presence-cam/observations',headers=headers)
        self.assertEqual(response.status,403)

class Evidence(unittest.TestCase):
    def test_root_scalar_fresh_stale_invalid_and_clock_anchor(self):
        spec=importlib.util.spec_from_file_location('tested_motion_status',BASE/'motion_status.py');M=importlib.util.module_from_spec(spec);spec.loader.exec_module(M)
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);p=root/'presence';h=root/'presence-health'
            for path,text in ((p,'990.000\n'),(h,'100.000\n')):path.write_text(text);path.chmod(0o644)
            source=M.Source(p,h,trust_root=root,owner=os.getuid())
            value=source.sample(1000.,100.);self.assertEqual(value,{'status':'fresh','reading_age_s':0.,'motion_age_s':10.})
            h.write_text('101.000\n')
            self.assertEqual(source.sample(5000.,101.)['motion_age_s'],11.)
            self.assertEqual(source.sample(5000.,107.)['status'],'stale')
            h.chmod(0o666);self.assertEqual(source.sample(5000.,107.)['status'],'unavailable')
            h.unlink();h.symlink_to(p);self.assertEqual(source.sample(5000.,107.)['status'],'unavailable')
if __name__=='__main__':unittest.main()
