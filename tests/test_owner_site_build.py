"""Owner site build output (services/lumenos-control/site-src -> server/site): the committed
index.html/app.js/app.css are served with the right types under the CSP, staged into the image,
listed in OpenAPI, carry the bundled code's license notices, and (when Node and npm are installed)
are identical to a fresh build from the pinned lockfile. No device or PAM access; the fresh build
may run `npm ci` once (registry or npm cache) when site-src/node_modules is missing or stale."""
import importlib.machinery
import importlib.util
from pathlib import Path
import os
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
        css=(SITE/'app.css').read_text()
        self.assertIn('url(/outfit.woff2)',css) # the owner UI
        self.assertIn('url(/manrope.woff2)',css) # the face editor's sample glass (the Mirror's own type)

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


class SiteInventory(unittest.TestCase):
    # server/site holds exactly these. qrcode.js is build-only (imported by the bundle): never served or staged.
    EXPECTED={'index.html','app.js','app.css','owner.css','face-model.js','agent.html','manrope.woff2','manrope-OFL.txt','outfit.woff2','outfit-OFL.txt','qrcode.js','icon.svg','icon-32.png','icon-180.png'}
    def test_site_folder_holds_only_known_files(self):
        self.assertEqual({p.name for p in SITE.iterdir()},self.EXPECTED)
    def test_served_and_staged_assets_exist_and_qrcode_is_build_only(self):
        import runtime as R
        served=set(R.STATIC.values());stage=load('stage_control_inv',BASE/'stage-control.py')
        staged={f[5:] for f in stage.FILES if f.startswith('site/')}-{'openapi.json','skill.md'}
        for name in served|staged:self.assertTrue((SITE/name).is_file(),name)
        self.assertNotIn('qrcode.js',served);self.assertNotIn('qrcode.js',staged)
        self.assertEqual(served|staged|{'qrcode.js'},self.EXPECTED)


class WebIcon(unittest.TestCase):
    # Made by site-src/icon/build-icons.sh from site-src/icon/icon.svg.
    def test_served_svg_is_the_source_and_pngs_have_their_sizes(self):
        import struct
        self.assertEqual((SITE/'icon.svg').read_bytes(),(SRC/'icon/icon.svg').read_bytes())
        for size in (32,180):
            raw=(SITE/f'icon-{size}.png').read_bytes()
            self.assertEqual(raw[:8]+raw[12:16],b'\x89PNG\r\n\x1a\nIHDR')
            width,height,_depth,colour=struct.unpack('>IIBB',raw[16:26])
            self.assertEqual((width,height),(size,size))
            self.assertIn(colour,(0,2,3));self.assertNotIn(b'tRNS',raw) # opaque: no alpha channel, no transparent palette entry
    def test_pages_link_the_icon_and_the_server_types_it(self):
        import runtime as R
        runtime=(BASE/'runtime.py').read_text()
        self.assertEqual({p:R.STATIC[p] for p in ('/icon.svg','/icon-180.png','/favicon.ico')},{'/icon.svg':'icon.svg','/icon-180.png':'icon-180.png','/favicon.ico':'icon-32.png'})
        for name,mime in (('icon.svg','image/svg+xml'),('icon-180.png','image/png'),('icon-32.png','image/png')):
            self.assertIn(f"'{name}':'{mime}'",runtime)
        self.assertIn("img-src 'self'",runtime)
        for page in (SITE/'index.html',SRC/'index.html'):
            html=page.read_text()
            self.assertRegex(html,r'<link rel="icon" href="/icon\.svg" type="image/svg\+xml"')
            self.assertRegex(html,r'<link rel="apple-touch-icon" href="/icon-180\.png"')
            self.assertRegex(html,r'<meta name="theme-color" content="#000000"')
        self.assertIn('<link rel="icon" href="/icon.svg" type="image/svg+xml">',(SITE/'agent.html').read_text())
        spec=load('openapi_spec_icon',BASE/'openapi_spec.py').build()
        for path,mime in (('/icon.svg','image/svg+xml'),('/icon-180.png','image/png'),('/favicon.ico','image/png')):
            self.assertIn(mime,spec['paths'][path]['get']['responses']['200']['content'])


@unittest.skipUnless(shutil.which('node') and shutil.which('npm'),'node and npm required to rebuild the owner site')
class FreshBuild(unittest.TestCase):
    def test_committed_output_matches_a_fresh_build(self):
        result=subprocess.run([str(ROOT/'scripts/check-owner-site-build.sh')],capture_output=True,text=True,timeout=600)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
    def test_stale_or_tampered_output_fails(self):
        import tempfile
        for name in BUILT:
            with self.subTest(name=name),tempfile.TemporaryDirectory() as folder:
                copy=Path(folder)/'site';shutil.copytree(SITE,copy)
                with open(copy/name,'ab') as f:f.write(b'\n/* stale */\n')
                env={**os.environ,'LUMENOS_OWNER_SITE_DIR':str(copy)}
                result=subprocess.run([str(ROOT/'scripts/check-owner-site-build.sh')],capture_output=True,text=True,timeout=600,env=env)
                self.assertEqual(result.returncode,1,result.stdout+result.stderr);self.assertIn('STALE',result.stderr)
    def test_missing_toolchain_fails_when_required(self):
        env={'PATH':'/nonexistent','LUMENOS_REQUIRE_OWNER_BUILD':'1'}
        result=subprocess.run(['/bin/bash',str(ROOT/'scripts/check-owner-site-build.sh')],capture_output=True,text=True,env=env)
        self.assertEqual(result.returncode,1,result.stdout+result.stderr)
        result=subprocess.run(['/bin/bash',str(ROOT/'scripts/check-owner-site-build.sh')],capture_output=True,text=True,env={'PATH':'/nonexistent'})
        self.assertEqual(result.returncode,0);self.assertIn('SKIP',result.stdout)


if __name__=='__main__':
    unittest.main()
