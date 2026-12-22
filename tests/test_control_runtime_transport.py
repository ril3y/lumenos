"""Real local TLS and kernel Unix peer checks, no real credentials/PAM."""
import asyncio
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import unittest
from aiohttp import ClientSession, TCPConnector, UnixConnector, web
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'services/lumenos-control/server'))
import runtime as R

class Auth:
    async def check(self,password=None):return 'fake-epoch' if password in (None,'synthetic-password')else None

class Transport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.control=R.Control(self.root,auth=Auth())
        self.runners=[]
    async def asyncTearDown(self):
        for runner in self.runners:await runner.cleanup()
        self.control.close();self.temp.cleanup()
    async def serve(self,app,*,unix=None,tls=None):
        runner=web.AppRunner(app,access_log=None);await runner.setup();self.runners.append(runner)
        if unix:site=web.UnixSite(runner,str(unix))
        else:site=web.TCPSite(runner,'127.0.0.1',0,ssl_context=tls)
        await site.start();return site
    async def test_unix_feed_and_owner_dismiss_are_bound_to_kernel_uid(self):
        socket=self.root/'kiosk.sock';await self.serve(R.create_kiosk_app(self.control,uid=os.getuid()),unix=socket)
        key=self.control.tokens.create('sample',['cards:write'],None,self.control.utc())
        self.control.action(key['id'],'sample-request','show',{'schema':1,'id':'sample','type':'text','content':{'body':'Sample'}})
        async with ClientSession(connector=UnixConnector(path=str(socket)))as c:
            async with c.get('http://localhost/display?layout=regions-v2')as r:
                frame=(await r.json())['display'];self.assertEqual(len(frame['entries']),1)
            self.assertEqual(self.control.face_layout,'regions-v2')
            async with c.get('http://localhost/display')as r:self.assertEqual(r.status,200)
            self.assertIsNone(self.control.face_layout)
            row=frame['entries'][0]
            async with c.post('http://localhost/dismiss',json={'publisher':row['publisher'],'id':'sample','revision':row['revision']})as r:self.assertEqual(r.status,200)
        self.assertEqual(self.control.frame(self.control.kiosk_principal)['entries'],[])
        bad=self.root/'bad.sock';await self.serve(R.create_kiosk_app(self.control,uid=os.getuid()+1),unix=bad)
        async with ClientSession(connector=UnixConnector(path=str(bad)))as c:
            async with c.get('http://localhost/display')as r:self.assertEqual(r.status,403)
    async def test_verified_tls_owner_site_and_agent_flow(self):
        key=self.root/'tls.key';cert=self.root/'tls.pem'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost,IP:127.0.0.1'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
        # Explicit origin Host is checked, independent of the ephemeral bind port.
        app=R.create_app(self.control,origin='https://mirror.test:8443',networks=['127.0.0.0/8'])
        site=await self.serve(app,tls=ctx);port=site._server.sockets[0].getsockname()[1]
        trust=ssl.create_default_context(cafile=str(cert));url=f'https://127.0.0.1:{port}'
        async with ClientSession(connector=TCPConnector(ssl=trust))as c:
            async with c.get(url+'/',headers={'Host':'mirror.test:8443'})as r:
                self.assertEqual(r.status,200);self.assertIn('src="/app.js"',await r.text());self.assertNotIn('unsafe-inline',r.headers['Content-Security-Policy'])
            # The sign-in form is rendered by the owner site bundle (site-src), not static markup.
            async with c.get(url+'/app.js',headers={'Host':'mirror.test:8443'})as r:self.assertEqual(r.status,200);self.assertIn('Mirror password',await r.text())
            async with c.post(url+'/owner/login',headers={'Host':'mirror.test:8443','Origin':'https://mirror.test:8443'},json={'password':'synthetic-password'})as r:
                self.assertEqual(r.status,200);cookie=r.headers['Set-Cookie'];self.assertIn('Secure',cookie);self.assertIn('HttpOnly',cookie);self.assertIn('SameSite=Strict',cookie)
        async with ClientSession()as c:
            with self.assertRaises(Exception):
                async with c.get(url+'/'):pass
    async def test_network_allowlist_and_duplicate_body_keys_refuse(self):
        site=await self.serve(R.create_app(self.control,origin='https://mirror.test:8443',networks=['192.168.0.0/16']))
        port=site._server.sockets[0].getsockname()[1]
        async with ClientSession()as c:
            async with c.get(f'http://127.0.0.1:{port}/',headers={'Host':'mirror.test:8443'})as r:self.assertEqual(r.status,403)
        with self.assertRaises(R.Refused):R.parse(b'{"x":1,"x":2}')
        with self.assertRaises(R.Refused):R.parse(b'{"x":NaN}')
        self.assertFalse(R.identifier('../x'))

    @unittest.skipUnless(os.environ.get('LS_MCP_PYTHON'),'set LS_MCP_PYTHON to the isolated reviewed MCP environment')
    async def test_real_curl_and_mcp_demo_against_the_runtime(self):
        import socket
        key=self.root/'demo-tls.key';cert=self.root/'demo-tls.pem'
        subprocess.run(['openssl','req','-x509','-newkey','ed25519','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1'],check=True,capture_output=True)
        cert.chmod(0o644);ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();sock.setblocking(False)
        origin='https://127.0.0.1:'+str(sock.getsockname()[1])
        runner=web.AppRunner(R.create_app(self.control,origin=origin,networks=['127.0.0.0/8']),access_log=None)
        await runner.setup();self.runners.append(runner);await web.SockSite(runner,sock,ssl_context=ctx).start()
        grant=self.control.tokens.create('demo',['cards:write','state:read'],None,self.control.utc())
        token=self.root/'demo.token';token.write_text(grant['key']);token.chmod(0o600)
        config=self.root/'demo.json';config.write_text(json.dumps({'schema':1,'base_url':origin,'token_file':str(token),'ca_file':str(cert),'allow_loopback':True}));config.chmod(0o600)
        async def synthetic_face():
            while True:self.control.face_seen=self.control.clock();await asyncio.sleep(.1)
        heartbeat=asyncio.create_task(synthetic_face())
        try:
            result=await asyncio.to_thread(subprocess.run,[os.environ['LS_MCP_PYTHON'],'-I',str(ROOT/'services/lumenos-control/host/demo-display.py'),'--config',str(config),'--mode','both','--pause','0'],capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr);self.assertIn('curl POST /v1/show',result.stdout);self.assertIn('MCP show',result.stdout);self.assertIn('"placement": "card"',result.stdout);self.assertIn('"placement": "toast"',result.stdout)
            self.assertNotIn(grant['key'],result.stdout+result.stderr)
            rows=self.control.frame(self.control.kiosk_principal)['entries'];self.assertEqual(len(rows),2)
            self.assertEqual({r['message']['placement']for r in rows},{'toast'})
            before=self.control.tokens.db.execute('SELECT last_used FROM keys WHERE id=?',(grant['id'],)).fetchone()
            wrong=self.root/'wrong-demo.pem'
            subprocess.run(['openssl','req','-x509','-newkey','ed25519','-nodes','-keyout',str(self.root/'wrong-demo.key'),'-out',str(wrong),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1'],check=True,capture_output=True)
            wrong.chmod(0o644);cfg=json.loads(config.read_text());cfg['ca_file']=str(wrong);config.write_text(json.dumps(cfg))
            rejected=await asyncio.to_thread(subprocess.run,[os.environ['LS_MCP_PYTHON'],'-I',str(ROOT/'services/lumenos-control/host/demo-display.py'),'--config',str(config),'--mode','curl','--pause','0'],capture_output=True,text=True,timeout=15)
            self.assertNotEqual(rejected.returncode,0);self.assertNotIn(grant['key'],rejected.stdout+rejected.stderr)
            self.assertEqual(before,self.control.tokens.db.execute('SELECT last_used FROM keys WHERE id=?',(grant['id'],)).fetchone())
        finally:
            heartbeat.cancel()
            try:await heartbeat
            except asyncio.CancelledError:pass
