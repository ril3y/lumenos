"""Offline overlay archives must never contain an entry that can chmod /."""
import importlib.util,os,tarfile,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
class Archive(unittest.TestCase):
 def test_archive_omits_root_normalizes_dirs_and_preserves_existing_root_on_extract(self):
  spec=importlib.util.spec_from_file_location('control_archive',ROOT/'scripts/package-control-overlay.py');P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
  with tempfile.TemporaryDirectory()as folder:
   folder=Path(folder);tree=folder/'stage';tree.mkdir(mode=0o775);tree.chmod(0o775)
   (tree/'etc').mkdir();(tree/'etc/test').write_text('synthetic');(tree/'etc/test').chmod(0o644)
   target=folder/'tar';P.pack(tree,target,validate=False)
   with tarfile.open(target)as t:
    self.assertNotIn('.',t.getnames());self.assertNotIn('./',t.getnames())
    self.assertTrue(all(not m.mode&0o022 for m in t.getmembers()))
    self.assertTrue(all(m.uid==m.gid==0 for m in t.getmembers()))
    dest=folder/'dest';dest.mkdir(mode=0o755)
    # Regular extraction is already harmless to the destination root; documented
    # --no-overwrite-dir adds protection for all existing ancestor directories.
    t.extractall(dest,filter='data');self.assertEqual(dest.stat().st_mode&0o777,0o755)
   repeat=folder/'repeat.tar';P.pack(tree,repeat,validate=False);self.assertEqual(target.read_bytes(),repeat.read_bytes())
   with self.assertRaises(FileExistsError):P.pack(tree,target,validate=False)
   import subprocess
   protected=folder/'protected';protected.mkdir(mode=0o755);(protected/'etc').mkdir(mode=0o750)
   subprocess.run(['tar','--no-overwrite-dir','-xpf',str(target),'-C',str(protected)],check=True,capture_output=True)
   self.assertEqual(protected.stat().st_mode&0o777,0o755);self.assertEqual((protected/'etc').stat().st_mode&0o777,0o750)
   with self.assertRaisesRegex(ValueError,'outside overlay'):P.pack(tree,tree/'bad.tar',validate=False)

 @unittest.skipUnless(os.environ.get('LS_CONTROL_STAGE'),'set LS_CONTROL_STAGE for the real staged component archive gate')
 def test_actual_staged_overlay_archive_has_no_root_entry(self):
  spec=importlib.util.spec_from_file_location('real_control_archive',ROOT/'scripts/package-control-overlay.py');P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
  with tempfile.TemporaryDirectory()as folder:
   path=Path(folder)/'real.tar';P.pack(Path(os.environ['LS_CONTROL_STAGE']),path)
   with tarfile.open(path)as t:
    self.assertNotIn('.',t.getnames());self.assertNotIn('./',t.getnames())
    self.assertTrue(all(m.mode==0o755 for m in t.getmembers()if m.isdir()))
    self.assertTrue(all(not m.mode&0o022 for m in t.getmembers()if m.isfile()))
