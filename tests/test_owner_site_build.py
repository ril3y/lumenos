"""Owner site build output (services/lumenos-control/site-src -> server/site): the committed
index.html/app.js/app.css are served with the right types under the CSP, staged into the image,
listed in OpenAPI, carry the bundled code's license notices, and (when Node and npm are installed)
are identical to a fresh build from the pinned lockfile. No device or PAM access; the fresh build
may run `npm ci` once (registry or npm cache) when site-src/node_modules is missing or stale."""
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
BUILT=OUTPUTS+('owner.css',) # owner.css: the agent guide's styles, written from site-src/src/styles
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

    def test_bundle_carries_the_third_party_license_notices(self):
        head=(SITE/'app.js').read_text()[:8000]
        self.assertTrue(head.startswith('/*!'),'notices lead the bundle')
        for text in ('Copyright (c) Meta Platforms, Inc. and affiliates.','Copyright (c) 2009 Kazuhiko Arase',
                     'The above copyright notice and this permission notice shall be included in'):
            self.assertIn(text,head)
        self.assertIn('Kazuhiko Arase',(SITE/'qrcode.js').read_text()[:400],'vendored source keeps its notice')

    def test_agent_guide_styles_are_the_site_src_copy(self):
        self.assertEqual((SITE/'owner.css').read_bytes(),(SRC/'src/styles/owner.css').read_bytes())

    def test_runtime_stage_and_openapi_list_the_bundle(self):
        runtime=(BASE/'runtime.py').read_text()
        import runtime as R
        for path,name in (('/','index.html'),('/app.js','app.js'),('/app.css','app.css')):
            self.assertEqual(R.STATIC[path],name)
        for name,mime in (('app.js','text/javascript'),('app.css','text/css')):
            self.assertIn(f"'{name}':'{mime}'",runtime)
        stage=load('stage_control_site',BASE/'stage-control.py')
        for name in BUILT:self.assertIn('site/'+name,stage.FILES)
        spec=load('openapi_spec_site',BASE/'openapi_spec.py').build()
        for path in ('/app.js','/app.css'):self.assertIn(path,spec['paths'])


@unittest.skipUnless(shutil.which('node') and shutil.which('npm'),'node and npm required to rebuild the owner site')
class FreshBuild(unittest.TestCase):
    def test_committed_output_matches_a_fresh_build(self):
        result=subprocess.run([str(ROOT/'scripts/check-owner-site-build.sh')],capture_output=True,text=True,timeout=600)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__=='__main__':
    unittest.main()
