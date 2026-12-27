"""Owner motion evidence: service state is distinct from root sensor freshness."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import asyncio
from aiohttp.test_utils import TestClient,TestServer
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
sys.path.insert(0,str(BASE));import runtime as R

class Auth:
    async def check(self,password=None):return 'synthetic'if password in (None,'synthetic')else None
class Services:
    def __init__(self):self.status_calls=0;self.delay=0;self.release=None;self.started=None;self.changes=0
    def entries(self):return {p.stem:json.loads(p.read_text())for p in sorted((BASE/'services').glob('*.json'))}
    async def request(self,value):
        if value['op']=='status':
            self.status_calls+=1
            if self.status_calls==2 and self.started:self.started.set()
            if self.release:await self.release.wait()
            await asyncio.sleep(self.delay)
        else:self.changes+=1
        return {**self.entries()['presence-cam'],'mode':'automatic','active':'active','sub':'running','available':True,'enabled':'enabled','requires_ok':True,'inconsistent':False,'privacy_blocked':[]}

class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.control=R.Control(Path(self.temp.name),auth=Auth(),utc=lambda:2000000000.);self.services=Services()
        self.client=TestClient(TestServer(R.create_app(self.control,origin='https://mirror.test:8443',networks=['127.0.0.0/8'],service_client=self.services,motion_reader=lambda:{'status':'fresh','reading_age_s':.1,'motion_age_s':3.})))
        await self.client.start_server();self.headers={'Host':'mirror.test:8443','Origin':'https://mirror.test:8443'}
    async def asyncTearDown(self):await self.client.close();self.control.close();self.temp.cleanup()
    async def test_owner_mutation_runs_while_background_status_slots_are_full(self):
        response=await self.client.post('/owner/login',json={'password':'synthetic'},headers=self.headers);login=await response.json()
        headers=dict(self.headers,Cookie=response.headers['Set-Cookie'].split(';')[0],**{'X-CSRF-Token':login['csrf']})
        self.services.release=asyncio.Event();self.services.started=asyncio.Event()
        reads=[asyncio.ensure_future(self.client.get(path,headers=headers))for path in ('/owner/services','/owner/services/presence-cam/observations')]
        await asyncio.wait_for(self.services.started.wait(),1)
        try:
            mutation=await asyncio.wait_for(self.client.post('/owner/services/presence-cam',json={'mode':'off'},headers=headers),1)
            self.assertEqual(mutation.status,200);await mutation.read();self.assertEqual(self.services.changes,1)
        finally:
            self.services.release.set()
            for reply in await asyncio.gather(*reads):await reply.read()
    async def test_tabs_share_status_work_and_passive_cache_expires_but_manual_read_is_fresh(self):
        clock=[1000.];self.control.clock=lambda:clock[0];self.control._service_diagnostics.clock=lambda:clock[0];self.services.delay=.05
        response=await self.client.post('/owner/login',json={'password':'synthetic'},headers=self.headers)
        headers=dict(self.headers,Cookie=response.headers['Set-Cookie'].split(';')[0])
        passive=dict(headers,**{'X-Lumenos-Passive':'1'})
        path='/owner/services/presence-cam/observations'
        replies=await asyncio.gather(*(self.client.get(path,headers=passive)for _ in range(8)))
        self.assertTrue(all(r.status==200 for r in replies));self.assertEqual(self.services.status_calls,1)
        for r in replies:await r.read()
        response=await self.client.get(path,headers=passive);await response.read();self.assertEqual(self.services.status_calls,1)
        clock[0]+=3.001
        response=await self.client.get(path,headers=passive);await response.read();self.assertEqual(self.services.status_calls,2)
        response=await self.client.get(path,headers=headers);await response.read();self.assertEqual(self.services.status_calls,3)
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
