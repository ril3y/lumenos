"""Real SDK stdio + local synthetic HTTPS fixture; never Hermes/LLM/Mirror.

Run with the separate host test environment containing pinned mcp==2.3.0.
Certificates and test tokens are temporary; no trust store is modified.
"""
import asyncio
import http.server
import importlib.util
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT=Path(__file__).resolve().parents[1]
SERVER=ROOT/'services/lumenos-control/host/server.py'


@unittest.skipUnless(importlib.util.find_spec('mcp') and shutil.which('openssl'),'isolated mcp SDK and openssl required')
class Stdio(unittest.TestCase):
    def test_sdk_stdio_discovers_four_tools_and_uses_verified_https(self):
        from mcp import Client
        from mcp.client.stdio import StdioServerParameters
        calls=[];posted=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                calls.append((self.command,self.path,self.headers.get('Authorization')))
                body=b'{"schema":1,"display":{"awake":true,"page":"home"}}'
                self.send_response(200);self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            def do_POST(self):
                calls.append((self.command,self.path,self.headers.get('Authorization')))
                posted.append(json.loads(self.rfile.read(int(self.headers.get('Content-Length','0')))))
                body=b'{"schema":1,"id":"fixture-card"}'
                self.send_response(201);self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            def do_DELETE(self):
                calls.append((self.command,self.path,self.headers.get('Authorization')))
                self.send_response(204);self.end_headers()
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);cert=d/'cert.pem';key=d/'key.pem';token=d/'token';cfg=d/'config'
            subprocess.run(['openssl','req','-x509','-newkey','ed25519','-nodes',
                            '-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost',
                            '-addext','subjectAltName=IP:127.0.0.1'],check=True,capture_output=True,timeout=10)
            cert.chmod(0o644);token.write_text('a'*43+'\n');token.chmod(0o600)
            fixture=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cert,key)
            fixture.socket=context.wrap_socket(fixture.socket,server_side=True)
            thread=threading.Thread(target=fixture.serve_forever,daemon=True);thread.start()
            try:
                cfg.write_text(json.dumps(dict(schema=1,base_url=f'https://127.0.0.1:{fixture.server_port}',
                                               ca_file=str(cert),token_file=str(token),allow_loopback=True)))
                cfg.chmod(0o600)
                async def check():
                    params=StdioServerParameters(command=sys.executable,args=['-I',str(SERVER),'--config',str(cfg)],
                                                 env={'PATH':os.environ.get('PATH','/usr/bin:/bin')})
                    async with Client(params,read_timeout_seconds=10) as client:
                        tools=await client.list_tools()
                        self.assertEqual({t.name for t in tools.tools},{'show','notify','clear','get_state'})
                        tool=next(t for t in tools.tools if t.name=='show').model_dump(by_alias=True)
                        schema=tool.get('inputSchema',tool.get('input_schema'))
                        self.assertIn('stage',json.dumps(schema['properties']['placement']))
                        self.assertIn('card',json.dumps(schema['properties']['placement']))
                        result=await client.call_tool('get_state')
                        self.assertFalse(result.is_error)
                        value=result.structured_content
                        if value is None:
                            value=json.loads(''.join(c.text for c in result.content if c.type=='text'))
                        self.assertEqual(value['display']['page'],'home')
                        for name,args in [
                            ('show',dict(message={'schema':1,'id':'emails','type':'text','content':{'body':'<b>literal text</b>'}},idempotency_key='sdk-card',placement='card')),
                            ('notify',dict(message={'schema':1,'id':'notice','type':'notify','content':{'text':'Synthetic reminder'}},idempotency_key='sdk-notify')),
                            ('clear',dict(id='fixture-card'))]:
                            result=await client.call_tool(name,args)
                            self.assertFalse(result.is_error,name)
                asyncio.run(asyncio.wait_for(check(),20))
                self.assertEqual([(m,p) for m,p,_ in calls],
                                 [('GET','/v1/state'),('POST','/v1/show'),('POST','/v1/notify'),('DELETE','/v1/show/fixture-card')])
                self.assertTrue(all(a=='Bearer '+'a'*43 for _,_,a in calls))
                self.assertEqual(posted[0]['content']['body'],'<b>literal text</b>')
                self.assertEqual(posted[0]['placement'],'card')
                # A different self-signed certificate must not receive our bearer,
                # even with identical host/SAN and a working HTTPS server.
                wrong=d/'wrong.pem'
                subprocess.run(['openssl','req','-x509','-newkey','ed25519','-nodes',
                                '-keyout',str(d/'wrong-key.pem'),'-out',str(wrong),'-days','1',
                                '-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1'],
                               check=True,capture_output=True,timeout=10)
                wrong.chmod(0o644)
                config=json.loads(cfg.read_text());config['ca_file']=str(wrong);cfg.write_text(json.dumps(config))
                async def wrong_trust():
                    params=StdioServerParameters(command=sys.executable,args=['-I',str(SERVER),'--config',str(cfg)],
                                                 env={'PATH':os.environ.get('PATH','/usr/bin:/bin')})
                    async with Client(params,read_timeout_seconds=10) as client:
                        result=await client.call_tool('get_state')
                        self.assertTrue(result.is_error)
                        self.assertIn('tls_verification_failed',''.join(c.text for c in result.content if c.type=='text'))
                asyncio.run(asyncio.wait_for(wrong_trust(),20))
                self.assertEqual(len(calls),4,'wrong certificate never receives Authorization')
            finally:fixture.shutdown();fixture.server_close();thread.join(2)

    def test_invalid_private_config_fails_without_protocol_or_secret_output(self):
        p=subprocess.run([sys.executable,'-I',str(SERVER),'--config','/no/such/private-config'],
                         capture_output=True,text=True,timeout=10)
        self.assertNotEqual(p.returncode,0);self.assertEqual(p.stdout,'')
        self.assertNotIn('Traceback',p.stderr)


if __name__=='__main__':unittest.main()
