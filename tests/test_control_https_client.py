"""Host adapter tests: fake TLS sockets only, no live network/credentials."""
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location('mirror_https',ROOT/'services/lumenos-control/host/https_client.py')
H=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(H)


class Response:
    def __init__(self,body=b'{"schema":1}',status=200):self.stream=io.BytesIO(body);self.status=status
    def read(self,n):return self.stream.read(n)
    def getheader(self,name,default=None):return 'application/json' if name.lower()=='content-type' else default


class Connection:
    def __init__(self,*a,**kw):
        self.calls=[];self.closed=False;self.response=Response();self.peer='192.168.1.20';self.sock=self
    def connect(self):pass
    def getpeername(self):return (self.peer,8443)
    def request(self,*a,**kw):self.calls.append((a,kw))
    def getresponse(self):return self.response
    def close(self):self.closed=True


class HTTPS(unittest.TestCase):
    def setUp(self):
        self.conn=Connection()
        self.client=H.Client('https://mirror.local:8443','a'*43,'fixture-pem',
                              connection_factory=lambda *a,**k:self.conn,context_factory=lambda **kw:object())

    def fail(self,fn):
        with self.assertRaises(H.Refused):fn()

    def test_plaintext_userinfo_and_ambiguous_base_urls_are_rejected(self):
        for url in ('http://mirror.local','https://user:pw@mirror.local','https://mirror.local/v1',
                    'https://mirror.local?token=x','https://mirror.local#fragment'):
            self.fail(lambda url=url:H.Client(url,'a'*43,'x',context_factory=lambda **kw:object()))

    def test_pinned_context_is_used_and_tokens_only_enter_authorization_header(self):
        result=self.client.request('POST','/v1/cards',{'body':'literal'},'retry-1')
        self.assertEqual(result,{'schema':1});args,kw=self.conn.calls[0]
        self.assertEqual(args[:2],('POST','/v1/cards'))
        self.assertEqual(kw['headers']['Authorization'],'Bearer '+'a'*43)
        self.assertEqual(kw['headers']['Idempotency-Key'],'retry-1')
        self.assertNotIn('a'*43,args[1]);self.assertTrue(self.conn.closed)

    def test_public_peer_is_refused_before_sending_bearer(self):
        self.conn.peer='8.8.8.8'
        self.fail(lambda:self.client.request('GET','/v1/state'))
        self.assertEqual(self.conn.calls,[]);self.assertTrue(self.conn.closed)

    def test_owner_paths_absolute_urls_and_header_injection_are_not_adapter_operations(self):
        for path in ('/owner/v1/settings','https://evil/v1/state','/v1/cards/x/../../owner','/v1/state\r\nX: y'):
            self.fail(lambda path=path:self.client.request('GET',path))
        self.fail(lambda:self.client.request('POST','/v1/cards',{},'x\r\nBad: y'))
        self.assertEqual(self.conn.calls,[])

    def test_redirect_is_not_followed_and_private_error_body_is_not_echoed(self):
        self.conn.response=Response(b'private email body',302)
        try:self.client.request('GET','/v1/state')
        except H.Refused as e:self.assertNotIn('private email',str(e))
        else:self.fail('redirect accepted')
        self.assertEqual(len(self.conn.calls),1)

    def test_response_size_and_strict_json_are_enforced(self):
        for body in (b'x'*65537,b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":1e999}',b'[]'):
            self.conn.response=Response(body)
            self.fail(lambda:self.client.request('GET','/v1/state'))

    def test_oversized_request_refuses_before_any_connection(self):
        self.fail(lambda:self.client.request('POST','/v1/cards',{'body':'x'*16385},'retry'))
        self.assertEqual(self.conn.calls,[])

    def test_optional_deadline_budget_can_only_shorten_adapter_timeout(self):
        seen=[]
        self.client.connection_factory=lambda *a,**kw:(seen.append(kw['timeout']) or self.conn)
        self.client.request('GET','/v1/state',timeout=0.25)
        self.conn.response=Response()
        self.client.request('GET','/v1/state',timeout=100)
        self.assertEqual(seen,[0.25,10])
        for value in (0,-1,float('inf'),float('nan'),True,'1'):
            self.fail(lambda value=value:self.client.request('GET','/v1/state',timeout=value))
        self.assertEqual(seen,[0.25,10])

    def test_config_and_token_are_private_regular_single_link_files(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);token=d/'token';ca=d/'ca';cfg=d/'config'
            token.write_text('a'*43+'\n');token.chmod(0o600);ca.write_text('fake-ca');ca.chmod(0o644)
            cfg.write_text(json.dumps(dict(schema=1,base_url='https://mirror.local:8443',token_file=str(token),ca_file=str(ca))))
            cfg.chmod(0o600)
            kw=dict(connection_factory=lambda *a,**k:self.conn,context_factory=lambda **k:object())
            self.assertIsInstance(H.Client.from_config(cfg,**kw),H.Client)
            token.chmod(0o644);self.fail(lambda:H.Client.from_config(cfg,**kw));token.chmod(0o600)
            alias=d/'alias';os.link(token,alias);self.fail(lambda:H.Client.from_config(cfg,**kw));alias.unlink()
            original=d/'original';token.rename(original);token.symlink_to(original)
            self.fail(lambda:H.Client.from_config(cfg,**kw))


if __name__=='__main__':unittest.main()
