"""Owner-site update settings model (site-src/src/views/updates/settings/model.ts) under Node."""
import shutil
import subprocess
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parents[1] / 'services/lumenos-control/site-src'


@unittest.skipUnless(shutil.which('node'), 'node required for the owner-site model tests')
class OwnerUpdateSettingsModel(unittest.TestCase):
    def test_model_suite_passes(self):
        result = subprocess.run(
            ['node', '--experimental-strip-types', '--no-warnings', '--test', 'tests/update-settings.test.mjs'],
            cwd=SITE, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-2000:])
        self.assertIn('# fail 0', result.stdout)


if __name__ == '__main__':
    unittest.main()
