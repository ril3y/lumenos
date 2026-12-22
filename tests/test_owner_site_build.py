"""Owner site build output (services/lumenos-control/site-src -> server/site): the committed
index.html/app.js/app.css are served with the right types under the CSP, staged into the image,
listed in OpenAPI, and (when Node and the site-src dependencies are installed) identical to a
fresh build. No network, device or PAM access."""
import importlib.machinery
import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'services/lumenos-control/server'
SITE=BASE/'site'
SRC=ROOT/'services/lumenos-control/site-src'
OUTPUTS=('index.html','app.js','app.css')
sys.path.insert(0,str(BASE))


def load(name,path):
    loader=importlib.machinery.SourceFileLoader(name,str(path))
    spec=importlib.util.spec_from_loader(name,loader)
    module=importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class CommittedOutput(unittest.TestCase):
    def test_index_loads_only_the_fixed_bundle_without_inline_code(self):
        html=(SITE/'index.html').read_text()
        scripts=re.findall(r'<script\b[^>]*>(.*?)</script>',html,re.S|re.I)
        self.assertEqual(scripts,[''],'exactly one external script, no inline code')
        self.assertIn('<script type="module" crossorigin src="/app.js"></script>',html)
        self.assertIn('<link rel="stylesheet" crossorigin href="/app.css">',html)
        self.assertNotRegex(html,r'(?i)<style|\sstyle=|\son[a-z]+=')
        self.assertIn('<div id="root"></div>',html)
        self.assertIn('<symbol id="i-services"',html)

    def test_outputs_have_fixed_names_and_no_hashed_chunks(self):
        for name in OUTPUTS:self.assertTrue((SITE/name).is_file(),name)
        self.assertEqual([p.name for p in SITE.glob('app-*')],[])
        self.assertNotIn('import(',(SITE/'app.js').read_text(),'single bundle: no dynamic imports')
        self.assertIn('url(/manrope.woff2)',(SITE/'app.css').read_text())

    def test_runtime_stage_and_openapi_list_the_bundle(self):
        runtime=(BASE/'runtime.py').read_text()
        import runtime as R
        for path,name in (('/','index.html'),('/app.js','app.js'),('/app.css','app.css')):
            self.assertEqual(R.STATIC[path],name)
        for name,mime in (('app.js','text/javascript'),('app.css','text/css')):
            self.assertIn(f"'{name}':'{mime}'",runtime)
        stage=load('stage_control_site',BASE/'stage-control.py')
        for name in OUTPUTS:self.assertIn('site/'+name,stage.FILES)
        spec=load('openapi_spec_site',BASE/'openapi_spec.py').build()
        for path in ('/app.js','/app.css'):self.assertIn(path,spec['paths'])


@unittest.skipUnless(shutil.which('node') and shutil.which('npm') and (SRC/'node_modules').is_dir(),
                     'node, npm and site-src/node_modules required to rebuild the owner site')
class FreshBuild(unittest.TestCase):
    def test_committed_output_matches_a_fresh_build(self):
        result=subprocess.run([str(ROOT/'scripts/check-owner-site-build.sh')],capture_output=True,text=True,timeout=300)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__=='__main__':
    unittest.main()
