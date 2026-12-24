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
    def test_exclude_omits_exact_committed_files_only(self):
        self.assertEqual(M.copy_overlay(self.repo,self.root,owner=os.getuid(),group=os.getgid(),excludes=['usr/local/sbin/test']),1)
        self.assertFalse((self.root/'usr/local/sbin/test').exists());self.assertEqual((self.root/'etc/systemd/system/test.service').read_text(),'committed\n')
    def test_bad_unknown_and_duplicate_excludes_refuse_before_any_copy(self):
        bad=['','/usr/local/sbin/test','.','..','./usr/local/sbin/test','usr/local/sbin/../sbin/test','usr//local/sbin/test',
             'usr/local/sbin/test/','usr\\local\\sbin\\test','usr/local/sbin/te\nst','usr/local/sbin/te\x7fst','usr/local/sbin/*',
             'usr/local/sbin/t?st','usr/local/sbin/[t]est','usr/local','usr/local/sbin','etc','usr/local/sbin/missing']
        for e in bad:
            with self.subTest(exclude=e):
                with self.assertRaises(ValueError):M.copy_overlay(self.repo,self.root,owner=os.getuid(),group=os.getgid(),excludes=[e])
                self.assertEqual(list(self.root.iterdir()),[])
        with self.assertRaisesRegex(ValueError,'duplicate'):
            M.copy_overlay(self.repo,self.root,owner=os.getuid(),group=os.getgid(),excludes=['usr/local/sbin/test','usr/local/sbin/test'])
        self.assertEqual(list(self.root.iterdir()),[])
    def test_copies_the_named_commit_not_a_later_head(self):
        first=subprocess.check_output(['git','-C',str(self.repo),'rev-parse','HEAD'],text=True).strip()
        (self.repo/'rootfs/overlay/usr/local/sbin/test').write_text('later\n')
        self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qam','later')
        M.copy_overlay(self.repo,self.root,owner=os.getuid(),group=os.getgid(),commit=first)
        self.assertEqual((self.root/'usr/local/sbin/test').read_text(),'committed\n')
        for bad in ('main',first[:12],first.upper()):
            with self.assertRaisesRegex(ValueError,'40 lowercase hex'):M.copy_overlay(self.repo,self.root,owner=os.getuid(),group=os.getgid(),commit=bad)
    def test_command_line_exclude_is_repeatable(self):
        tool=self.repo/'image/copy-overlay.py';tool.parent.mkdir();tool.write_bytes((ROOT/'image/copy-overlay.py').read_bytes())
        out=subprocess.run(['python3','-I',str(tool),'--root',str(self.root),'--exclude','usr/local/sbin/test','--exclude','etc/systemd/system/test.service'],capture_output=True,text=True)
        # Both repeated excludes apply: nothing is left to copy (so no root-only chown is needed).
        self.assertEqual(out.returncode,0,out.stderr);self.assertIn('Committed overlay files: 0',out.stdout)
        stale=subprocess.run(['python3','-I',str(tool),'--root',str(self.root),'--exclude','usr/local/sbin/gone'],capture_output=True,text=True)
        self.assertNotEqual(stale.returncode,0);self.assertIn('names no committed overlay file',stale.stderr)

def build_image_debug_only():
    """DEBUG_ONLY_OVERLAY_FILES=( ... ) as written in image/build-image.sh."""
    text=(ROOT/'image/build-image.sh').read_text()
    body=text.split('DEBUG_ONLY_OVERLAY_FILES=(',1)[1].split(')',1)[0]
    return tuple(line.strip()for line in body.splitlines()if line.strip())

class ReleaseFlavor(unittest.TestCase):
    """The stager's release exclusion set is exactly check-image-profile.py's DEBUG_ONLY_FILES."""
    def test_build_image_exclusions_equal_profile_debug_only_files(self):
        spec=importlib.util.spec_from_file_location('profile_for_overlay',ROOT/'image/check-image-profile.py');P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
        self.assertEqual(build_image_debug_only(),P.DEBUG_ONLY_FILES)
        text=(ROOT/'image/build-image.sh').read_text()
        self.assertIn('if [[ "$IMAGE_FLAVOR" == release ]]; then',text)
        self.assertIn('copy-overlay.py" --root "$ROOT" --commit "$SOURCE_COMMIT" "${OVERLAY_EXCLUDES[@]}"',text)
        self.assertNotIn('stage-overlay',text)
    def test_release_omits_debug_retains_and_other_files_are_identical(self):
        debug_only=build_image_debug_only()
        with tempfile.TemporaryDirectory()as tmp:
            release=Path(tmp)/'release';debug=Path(tmp)/'debug';release.mkdir();debug.mkdir()
            M.copy_overlay(ROOT,release,owner=os.getuid(),group=os.getgid(),excludes=debug_only)
            M.copy_overlay(ROOT,debug,owner=os.getuid(),group=os.getgid())
            files=lambda r:{p.relative_to(r).as_posix():(p.read_bytes(),p.stat().st_mode&0o777)for p in r.rglob('*')if p.is_file()}
            rel,dbg=files(release),files(debug)
            for name in debug_only:
                self.assertNotIn(name,rel);self.assertIn(name,dbg)
            self.assertEqual(set(dbg)-set(rel),set(debug_only))
            self.assertEqual(rel,{k:v for k,v in dbg.items()if k not in debug_only})
if __name__=='__main__':unittest.main()
