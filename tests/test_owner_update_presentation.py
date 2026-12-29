"""Pure owner update presentation regressions under the pinned Node runtime."""
import shutil
import subprocess
import unittest
from pathlib import Path
SITE=Path(__file__).resolve().parents[1]/'services/lumenos-control/site-src'

@unittest.skipUnless(shutil.which('node'),'node required')
class UpdatePresentation(unittest.TestCase):
    def test_presentation_suite(self):
        result=subprocess.run(['node','--experimental-strip-types','--no-warnings','--test','tests/update-presentation.test.mjs'],
                              cwd=SITE,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout[-4000:]+result.stderr[-2000:])
        self.assertIn('# fail 0',result.stdout)
