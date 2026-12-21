"""Execute the shipped skill's examples against the actual tools and live core."""
import importlib.util
import inspect
import json
from pathlib import Path
import re
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
C=load('skill_core','services/lumenos-control/contract.py')
T=load('skill_tools','services/lumenos-control/host/display_tools.py')
class Skill(unittest.TestCase):
    def test_examples_replay_through_real_tools_and_policy(self):
        class Registry:
            def __init__(self):self.tools={}
            def tool(self):
                def add(fn):self.tools[fn.__name__]=fn;return fn
                return add
        with tempfile.TemporaryDirectory()as folder:
            core=C.DisplayCore(Path(folder),utc=lambda:2000000000.)
            try:
                key=core.create_key(core.owner_principal,'skill',['cards:write','state:read'],None)
                grant=core.authenticate_key(key['key'])
                class Client:
                    def request(self,method,path,body=None,key=None):
                        if method=='GET':return core.state(grant)
                        if method=='DELETE':return core.delete(grant,path.rsplit('/',1)[-1])
                        return core.action(grant,key,path.rsplit('/',1)[-1],body)
                registry=Registry();T.register(registry,Client())
                skill=(ROOT/'agents/skills/lumenos-mirror/SKILL.md').read_text()
                calls=[json.loads(raw)for raw in re.findall(r'```json\n(.*?)\n```',skill,re.S)]
                self.assertEqual({x['tool']for x in calls},set(registry.tools))
                for call in calls:
                    fn=registry.tools[call['tool']];inspect.signature(fn).bind(**call['arguments'])
                    result=fn(**call['arguments'])
                    self.assertIsInstance(result,dict)
                frame=core.frame(core.kiosk_principal)
                self.assertNotIn('headlines',{e['message']['id']for e in frame['entries']})
                self.assertEqual({e['message']['placement']for e in frame['entries']},{'card','half','toast'})
            finally:core.close()
