"""Committed overlay copy: ordinary host files only, no root/mount/chroot."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('overlay_copy',ROOT/'image/copy-overlay.py');M=importlib.util.module_from_spec(spec);spec.loader.exec_module(M)
class Copy(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name)
        self.repo=self.base/'repo';self.repo.mkdir();self.root=self.base/'stage';self.root.mkdir()
        def git(*a):return subprocess.run(['git','-C',str(self.repo),*a],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.git=git;git('init')
        for name in ('etc/systemd/system/test.service','usr/local/sbin/test'):
            p=self.repo/'rootfs/overlay'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('committed\n');p.chmod(0o755 if name.endswith('/test')else 0o644)
        git('add','rootfs');git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','fixture')
    def copy(self):return M.copy_overlay(self.repo,self.root,owner=os.getuid(),group=os.getgid())
    def test_modes_are_canonical_and_only_committed_content_is_copied(self):
        source=self.repo/'rootfs/overlay';(source/'usr/local/sbin/__pycache__').mkdir();(source/'usr/local/sbin/__pycache__/leak.pyc').write_bytes(b'untracked')
        for p in source.rglob('*'):
            if p.is_dir():p.chmod(0o775)
        (source/'usr/local/sbin/test').write_text('unreviewed working bytes')
        self.assertEqual(self.copy(),2)
        self.assertFalse((self.root/'usr/local/sbin/__pycache__').exists())
        for p in self.root.rglob('*'):
            self.assertEqual(p.stat().st_mode&0o777,0o755 if p.is_dir()or p.name=='test'else 0o644)
            if p.is_file():self.assertEqual(p.read_text(),'committed\n')
    def test_existing_group_writable_parents_are_normalized(self):
        p=self.root/'usr/local/sbin';p.mkdir(parents=True);(self.root/'usr/local').chmod(0o775)
        self.copy();self.assertEqual((self.root/'usr/local').stat().st_mode&0o777,0o755)
    def test_symlink_destination_refuses_before_any_copy(self):
        outside=self.base/'outside';outside.mkdir();(self.root/'usr').symlink_to(outside)
        with self.assertRaises(ValueError):self.copy()
        self.assertEqual(list(outside.iterdir()),[]);self.assertFalse((self.root/'etc').exists())
    def test_host_root_and_hardlinked_files_refuse(self):
        with self.assertRaises(ValueError):M.copy_overlay(self.repo,'/')
        p=self.root/'usr/local/sbin/test';p.parent.mkdir(parents=True);p.write_text('keep');os.link(p,self.base/'alias')
        with self.assertRaises(ValueError):self.copy()
        self.assertEqual(p.read_text(),'keep')
if __name__=='__main__':unittest.main()
