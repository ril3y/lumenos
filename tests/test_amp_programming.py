"""Exact patch application and actual C function fault tests, no kernel/device."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

REPO=Path(__file__).resolve().parents[1]
BASE=REPO/'tests/fixtures/tas5805m.post-series.c'
PATCH=REPO/'kernel/patches/0009-tas5805m-checked-programming-status.patch'


class AmpProgramming(unittest.TestCase):
    def test_exact_baseline_and_actual_patched_functions_under_asan_ubsan(self):
        self.assertEqual(hashlib.sha256(BASE.read_bytes()).hexdigest(),
                         '784f5d341bf6a99c38c5a1752751f7337caa2210cf9964e6e28e4a285a8026c0')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);target=root/'sound/soc/codecs/tas5805m.c'
            target.parent.mkdir(parents=True);target.write_bytes(BASE.read_bytes())
            c_patch=PATCH.read_text().split('--- a/sound/soc/codecs/Kconfig\n')[0]
            applied=subprocess.run(['patch','--directory',str(root),'--batch','--fuzz=0','-p1'],
                                   input=c_patch,text=True,capture_output=True)
            self.assertEqual(applied.returncode,0,applied.stdout+applied.stderr)
            run=subprocess.run(['python3',str(REPO/'tests/amp_programming_harness.py'),str(target),str(root)],
                               text=True,capture_output=True,timeout=30)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            rows=[json.loads(line) for line in run.stdout.splitlines() if line.startswith('{')]
            self.assertEqual([row['state'] for row in rows],['programmed','unqualified'])
            self.assertEqual(set(rows[0]),{'schema','state','firmware','sha256','bytes','generation','write_error'})
            self.assertEqual(rows[0]['generation'],1)
            self.assertEqual(rows[0]['write_error'],0)
            self.assertIn('22 fresh + 9 warm fault boundaries',run.stdout)


if __name__=='__main__':unittest.main()
