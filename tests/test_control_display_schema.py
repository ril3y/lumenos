"""Image/UI producer-consumer schema regression; no service/device needed."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'services/lumenos-control/server'))
from schema import display,Refused
FIXTURE=ROOT/'tests/fixtures/control-display-cases.json'
class DisplaySchema(unittest.TestCase):
    def test_all_types_and_prioritized_columns_normalize(self):
        rows=[display(x)for x in json.loads(FIXTURE.read_text())]
        self.assertEqual(len(rows),9)
        self.assertEqual(rows[-1]['content']['columns'][1],{'label':'Important','priority':0})
        for priority in (-1,6,True,'high'):
            with self.assertRaises(Refused):display({'schema':1,'id':'table','type':'table','content':{'columns':[{'label':'x','priority':priority}],'rows':[]}})
    @unittest.skipUnless(os.environ.get('LS_DISPLAY_UI'),'set LS_DISPLAY_UI to the standalone UI worktree')
    def test_real_javascript_consumer_and_schema_artifact_agree(self):
        ui=Path(os.environ['LS_DISPLAY_UI']).resolve()
        self.assertEqual((ui/'schemas/display-v1.json').read_bytes(),(ROOT/'services/lumenos-control/server/display-v1.json').read_bytes())
        script='import {normalizeDisplay} from '+json.dumps((ui/'apps/display-schema.js').as_uri())+';let text="";for await(const chunk of process.stdin)text+=chunk;process.stdout.write(JSON.stringify(JSON.parse(text).map(normalizeDisplay)));'
        result=subprocess.check_output(['node','--input-type=module','-e',script],input=FIXTURE.read_bytes(),timeout=10)
        self.assertEqual(json.loads(result),[display(x)for x in json.loads(FIXTURE.read_text())])
