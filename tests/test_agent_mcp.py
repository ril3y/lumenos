"""SDK boundary tests only; no MCP dependency, HTTP listener, or real host."""
import importlib.util
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location('agent_mcp_tools',ROOT/'services/lumenos-control/host/mcp_tools.py')
M=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


class FakeSDK:
    def __init__(self): self.tools={}
    def tool(self):
        def register(fn): self.tools[fn.__name__]=fn; return fn
        return register


class FakeMirror:
    def __init__(self): self.calls=[]
    def request(self,method,path,body=None,key=None):
        self.calls.append((method,path,body,key)); return {'ok':True}


class Tools(unittest.TestCase):
    def setUp(self):
        self.sdk=FakeSDK();self.client=FakeMirror();M.register(self.sdk,self.client,include_requests=True)

    def test_tools_are_only_fixed_mirror_operations(self):
        self.assertEqual(set(self.sdk.tools),{'get_state','show_card','clear',
                         'notify','next_request','keep_request','answer'})
        for forbidden in ('shell','camera','microphone','fetch_url','email','pair','revoke'):
            self.assertNotIn(forbidden,self.sdk.tools)

    def test_card_fields_are_data_and_request_route_is_fixed(self):
        self.sdk.tools['show_card']('Title','<script>literal</script>',[],60,'normal','retry-1')
        method,path,body,key=self.client.calls[-1]
        self.assertEqual((method,path,key),('POST','/v1/cards','retry-1'))
        self.assertEqual(body['body'],'<script>literal</script>')

    def test_ids_cannot_inject_paths_or_queries(self):
        for bad in ('../state','a?secret=1','/v1/pair','a/b'):
            with self.assertRaises(ValueError): self.sdk.tools['clear'](bad)
        self.assertEqual(self.client.calls,[])

    def test_request_wait_is_bounded(self):
        self.sdk.tools['next_request'](25)
        self.assertEqual(self.client.calls[-1][1],'/v1/requests?wait=25')
        with self.assertRaises(ValueError):self.sdk.tools['next_request'](999)

    def test_answer_is_bound_to_request_and_lease(self):
        self.sdk.tools['answer']('request-id','lease-id','Answer','Two emails',[],60,'retry-1')
        self.assertEqual(self.client.calls[-1][1],'/v1/requests/request-id/answer')
        self.assertEqual(self.client.calls[-1][2]['lease_id'],'lease-id')

    def test_renewal_has_only_a_fixed_route_and_lease(self):
        self.sdk.tools['keep_request']('request-id','lease-id')
        self.assertEqual(self.client.calls[-1],('POST','/v1/requests/request-id/lease',{'lease_id':'lease-id'},None))

    def test_hermes_default_is_only_the_four_display_tools(self):
        sdk=FakeSDK();M.register(sdk,self.client)
        self.assertEqual(set(sdk.tools),{'show_card','notify','clear','get_state'})


if __name__=='__main__':unittest.main()
