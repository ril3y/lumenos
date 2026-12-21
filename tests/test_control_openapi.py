"""The public OpenAPI document must match real routing and canonical payloads."""
import importlib.util,json,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
spec=importlib.util.spec_from_file_location('openapi_runtime',BASE/'runtime.py');R=importlib.util.module_from_spec(spec);spec.loader.exec_module(R)
class OpenAPI(unittest.TestCase):
    def test_generated_request_schema_and_every_runtime_route(self):
        spec=importlib.util.spec_from_file_location('control_openapi',BASE/'openapi_spec.py');O=importlib.util.module_from_spec(spec);spec.loader.exec_module(O)
        document=O.build(BASE/'display-v1.json')
        self.assertEqual(document['openapi'],'3.1.0')
        self.assertEqual(document['components']['schemas']['Display'],json.loads((BASE/'display-v1.json').read_text()))
        with tempfile.TemporaryDirectory()as folder:
            core=R.Control(Path(folder),auth=object(),utc=lambda:2000000000.)
            try:
                app=R.create_app(core,origin='https://mirror.test:8443',networks=['127.0.0.0/8'])
                actual={(r.resource.canonical,r.method.lower())for r in app.router.routes()}
                documented={(p,m)for p,ops in document['paths'].items()for m in ops if m in ('get','head','post','put','delete')}
                self.assertEqual(actual,documented)
                local=R.create_kiosk_app(core,uid=1234)
                actual_local={(r.resource.canonical,r.method.lower())for r in local.router.routes()}
                doc_local={(p,m)for p,ops in document['x-local-unix-routes'].items()for m in ops}
                self.assertEqual(actual_local,doc_local)
                self.assertNotIn('/display',document['paths'])
            finally:core.close()
        for path in ('/v1/show','/v1/notify','/v1/clear'):
            op=document['paths'][path]['post']
            self.assertEqual(op['security'],[{'bearerAuth':[]}])
            self.assertIn('Idempotency-Key',{x['name']for x in op['parameters']})
        self.assertEqual(document['paths']['/openapi.json']['get']['security'],[])
