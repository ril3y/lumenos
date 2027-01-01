"""Owner site Look in view: the pure state machine (start, refusals, renew, stop, leave) and its text
under the pinned Node runtime, and the route and Mirror-page link in the committed bundle."""
import shutil
import subprocess
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SITE=ROOT/'services/lumenos-control/site-src'
BUILT=ROOT/'services/lumenos-control/server/site'

@unittest.skipUnless(shutil.which('node'),'node required')
class LookInStateMachine(unittest.TestCase):
    def test_look_in_suite(self):
        result=subprocess.run(['node','--experimental-strip-types','--no-warnings','--test','tests/camera-look-in.test.mjs'],
                              cwd=SITE,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout[-4000:]+result.stderr[-2000:])
        self.assertIn('# fail 0',result.stdout)

class LookInSource(unittest.TestCase):
    def test_view_is_routed_and_needs_no_csp_change(self):
        routes=(SITE/'src/shell/routes.ts').read_text()
        self.assertIn("{ key: 'look', view: 'camera' }",routes)
        source=''.join(p.read_text() for p in sorted((SITE/'src/views/camera').iterdir()))
        for banned in ('blob:','createObjectURL','<canvas','new Worker','sendBeacon'):self.assertNotIn(banned,source)
        self.assertIn('keepalive',source);self.assertIn("'X-CSRF-Token'",source)
    def test_committed_bundle_carries_the_view(self):
        app=(BUILT/'app.js').read_text()
        for text in ('/owner/camera/view','This cannot be turned off.','camera_view','#mirror/look'):self.assertIn(text,app)
        self.assertIn('#view-camera',(BUILT/'app.css').read_text())

if __name__=='__main__':
    unittest.main()
