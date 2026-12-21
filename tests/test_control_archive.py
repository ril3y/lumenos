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
   with self.assertRaises(FileExistsError):P.pack(tree,target,validate=False)
