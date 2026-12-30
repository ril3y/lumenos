"""Real released dispatcher baselines across forward boot and rollback; private files only."""
import hashlib
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'services/lumenos-update/update-policy'
FROZEN = ROOT / 'services/lumenos-update/update-dispatch'
FIXTURES = ROOT / 'tests/fixtures/update-policy'
PINS = {'0.7.1': 'c6971a22e644d8b4ceec0d2f4cd203b1734fc1364e27ed07128f95ed282aa775',
        '0.7.2': 'a2ec6afa514ab76fd0a0b309ee8446684beb7273c2146c29b6f623aacfb58922'}

def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module

P = load('image_update_policy', SOURCE)

class UpdatePolicy(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(); self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name); self.root.chmod(0o700)
        self.base = os.open(self.root, os.O_PATH|os.O_DIRECTORY)
        self.addCleanup(os.close, self.base)
        self.files = P.Files(self.base, os.geteuid()); self.addCleanup(self.files.close)
        self.write(P.TEMPLATE, FROZEN.read_bytes())
    def write(self, path, raw, mode=0o644):
        target = self.root / path.lstrip('/')
        target.parent.mkdir(parents=True, exist_ok=True)
        parent = target.parent
        while parent != self.root: parent.chmod(0o755); parent = parent.parent
        target.write_bytes(raw); target.chmod(mode)
        return target
    def target(self): return self.root / P.TARGET.lstrip('/')
    def test_files_refuse_hardlinked_and_nonregular_leaves(self):
        leaf=self.write('/owned/guard',b'owned guard bytes\n')
        alias=leaf.with_name('alias');os.link(leaf,alias)
        with self.assertRaisesRegex(P.Refused,'file is unsafe'):self.files.read('/owned/guard')
        alias.unlink();leaf.unlink()
        for kind in ('symlink','fifo','directory'):
            with self.subTest(kind=kind):
                if kind=='symlink':leaf.symlink_to(self.root/P.TEMPLATE.lstrip('/'))
                elif kind=='fifo':os.mkfifo(leaf)
                else:leaf.mkdir()
                with self.assertRaisesRegex(P.Refused,'file is unsafe'):self.files.read('/owned/guard')
                if kind=='directory':leaf.rmdir()
                else:leaf.unlink()

    def test_files_refuse_foreign_owner_consistently_at_read_boundary(self):
        leaf=self.write('/owned/guard',b'owned guard bytes\n');inode=leaf.stat().st_ino
        real_fstat=P.os.fstat;real_stat=P.os.stat
        def foreign(info):
            if info.st_ino!=inode:return info
            # Model a foreign-owned inode consistently without chown/accounts.
            fields=('st_dev','st_ino','st_mode','st_uid','st_gid','st_nlink','st_size','st_mtime_ns','st_ctime_ns')
            values={name:getattr(info,name) for name in fields}
            values['st_uid']=self.files.owner+1
            return SimpleNamespace(**values)
        with patch.object(P.os,'fstat',side_effect=lambda fd:foreign(real_fstat(fd))), \
             patch.object(P.os,'stat',side_effect=lambda *a,**kw:foreign(real_stat(*a,**kw))):
            with self.assertRaisesRegex(P.Refused,'file is unsafe'):self.files.read('/owned/guard')
        self.assertEqual(leaf.read_bytes(),b'owned guard bytes\n')

    def test_files_refuse_group_or_other_writable_regular_leaf(self):
        for mode in (0o664,0o646,0o666):
            with self.subTest(mode=oct(mode)):
                self.write('/owned/guard',b'owned guard bytes\n',mode)
                with self.assertRaisesRegex(P.Refused,'file is unsafe'):self.files.read('/owned/guard')

    def test_read_leaf_open_explicitly_uses_nofollow(self):
        self.write('/owned/guard',b'owned guard bytes\n');opened=[];real=P.os.open
        def observe(path,flags,*args,**kwargs):
            if path=='guard':opened.append(flags)
            return real(path,flags,*args,**kwargs)
        with patch.object(P.os,'open',side_effect=observe):
            self.assertEqual(self.files.read('/owned/guard'),b'owned guard bytes\n')
        # Removing this flag can still meet a later name-stamp refusal on an
        # actual symlink. Pin the first syscall boundary, not that later defense.
        self.assertEqual(len(opened),1)
        self.assertTrue(opened[0]&os.O_NOFOLLOW,'leaf must open with O_NOFOLLOW')

    def test_parent_walk_refuses_an_owned_symlink_directory(self):
        directory=self.root/'owned';directory.mkdir();directory.chmod(0o755)
        (self.root/'alias').symlink_to(directory,target_is_directory=True)
        with self.assertRaises(OSError):
            fd,_=self.files.parent('/alias/guard')
            os.close(fd)  # Also avoid fd leakage if a mutant unexpectedly returns.
        self.assertTrue((self.root/'alias').is_symlink())

    def test_directory_safety_refuses_writable_and_foreign_owner(self):
        directory=self.root/'owned';directory.mkdir();fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
        self.addCleanup(os.close,fd)
        for mode in (0o775,0o757):
            directory.chmod(mode)
            with self.assertRaisesRegex(P.Refused,'directory is unsafe'):self.files.directory(fd)
        directory.chmod(0o755);real=P.os.fstat
        def foreign(check_fd):
            info=real(check_fd)
            if check_fd!=fd:return info
            return SimpleNamespace(st_mode=info.st_mode,st_uid=self.files.owner+1)
        with patch.object(P.os,'fstat',side_effect=foreign):
            with self.assertRaisesRegex(P.Refused,'directory is unsafe'):self.files.directory(fd)

    def test_read_refuses_name_replaced_after_held_fd_read(self):
        leaf=self.write('/owned/guard',b'original owned bytes\n')
        replacement=self.write('/owned/replacement',b'other owned bytes\n')
        directory,name=self.files.parent('/owned/guard');self.addCleanup(os.close,directory)
        real=P.os.stat;changed=[]
        def replace_name(path,*args,**kwargs):
            if path==name and kwargs.get('dir_fd')==directory and kwargs.get('follow_symlinks') is False:
                os.replace(replacement,leaf);changed.append(True)
            return real(path,*args,**kwargs)
        with patch.object(P.os,'stat',side_effect=replace_name):
            with self.assertRaisesRegex(P.Refused,'scheduled policy name changed'):
                self.files.read_at(directory,name)
        self.assertEqual(changed,[True]);self.assertEqual(leaf.read_bytes(),b'other owned bytes\n')

    def test_verify_requires_exact_guard_mode_without_repair(self):
        P.install(self.files);target=self.target();raw=target.read_bytes()
        for mode in (0o700,0o4755):
            with self.subTest(mode=oct(mode)):
                target.chmod(mode);inode=target.stat().st_ino
                with self.assertRaisesRegex(P.Refused,'scheduled policy existing mode differs'):
                    P.install(self.files,verify_only=True)
                self.assertEqual((target.read_bytes(),target.stat().st_ino,stat.S_IMODE(target.stat().st_mode)),(raw,inode,mode))
        target.chmod(0o755);P.install(self.files,verify_only=True)

    def test_exact_released_source_pins_and_frozen_fresh_body(self):
        for version, expected in PINS.items():
            self.assertEqual(hashlib.sha256((FIXTURES / ('dispatch-'+version+'.py')).read_bytes()).hexdigest(), expected)
        self.assertEqual(hashlib.sha256(FROZEN.read_bytes()).hexdigest(), PINS['0.7.1'])
        self.assertEqual(set(P.COMPATIBLE_DISPATCHES), set(PINS.values()))
    def test_each_real_old_root_forward_new_then_same_old_root_keeps_its_baseline(self):
        for version in PINS:
            with self.subTest(version=version):
                self.setUp()
                raw = (FIXTURES / ('dispatch-'+version+'.py')).read_bytes()
                legacy = load('legacy_policy_'+version, FIXTURES / ('dispatch-'+version+'.py'))
                old_files = legacy.Files(self.base, os.geteuid()); self.addCleanup(old_files.close)
                self.write(P.TEMPLATE, raw)
                consent = self.write('/etc/lumenos/update.conf', b'UI_AUTO_INSTALL=0\nOS_AUTO_INSTALL=0\n')
                legacy.install(old_files)               # actually booted N produces its /etc
                self.assertEqual(self.target().read_bytes(), raw)
                self.write(P.TEMPLATE, FROZEN.read_bytes())  # image switched; persistent /etc untouched
                inode = self.target().stat().st_ino
                P.install(self.files)
                P.install(self.files, verify_only=True)
                self.assertEqual(self.target().read_bytes(), raw)
                self.assertNotEqual(self.target().stat().st_ino, inode, 'atomic copy-up preserves exact bytes')
                self.assertEqual(stat.S_IMODE(self.target().stat().st_mode), 0o755)
                self.write(P.TEMPLATE, raw)              # genuine old N image again, same /etc
                legacy.install(old_files)
                legacy.install(old_files, verify_only=True)
                self.assertEqual(self.target().read_bytes(), raw)
                self.assertEqual(consent.read_bytes(), b'UI_AUTO_INSTALL=0\nOS_AUTO_INSTALL=0\n')
    def test_both_baselines_keep_old_updaters_check_only(self):
        for version in PINS:
            legacy = load('legacy_check_only_'+version, FIXTURES / ('dispatch-'+version+'.py'))
            old_files = legacy.Files(self.base, os.geteuid()); self.addCleanup(old_files.close)
            for component in ('ui', 'os'):
                self.write(legacy.UPDATERS[component], (FIXTURES/(component+'-legacy-arguments.py')).read_bytes(), 0o755)
                self.assertEqual(legacy.dispatch(old_files, component), 0)

    def test_fresh_install_publishes_only_frozen_baseline_and_exact_dropins(self):
        P.install(self.files); P.install(self.files, verify_only=True)
        self.assertEqual(self.target().read_bytes(), FROZEN.read_bytes())
        for component, unit in (('ui','lumenos-update'), ('os','lumenos-os-update')):
            path = self.root/'etc/systemd/system'/(unit+'.service.d/50-owner-automatic-policy.conf')
            self.assertEqual(path.read_text(), '[Service]\nExecStart=\nExecStart='+P.TARGET+' '+component+'\n')
    def test_unknown_guard_and_modes_never_replace_the_file(self):
        for raw, mode in [(b'owner custom policy\n',0o755), (FROZEN.read_bytes(),0o644)]:
            target = self.write(P.TARGET, raw, mode); before = target.stat().st_ino
            with self.assertRaises(P.Refused): P.install(self.files)
            self.assertEqual((target.read_bytes(), target.stat().st_ino), (raw, before))
            self.assertEqual(list(target.parent.glob('.update-policy-*')), [])
    def test_foreign_dropin_is_refused_before_any_guard_publication(self):
        path = self.write('/etc/systemd/system/lumenos-os-update.service.d/50-owner-automatic-policy.conf', b'custom\n')
        with self.assertRaises(P.Refused): P.install(self.files)
        self.assertFalse(self.target().exists()); self.assertEqual(path.read_bytes(), b'custom\n')
    def test_verify_refuses_missing_tampered_guard_or_dropin_without_repair(self):
        with self.assertRaises(P.Refused): P.install(self.files, verify_only=True)
        P.install(self.files)
        for path in (self.target(), self.root/'etc/systemd/system/lumenos-update.service.d/50-owner-automatic-policy.conf'):
            before = path.read_bytes(); path.write_bytes(b'changed\n')
            with self.assertRaises(P.Refused): P.install(self.files, verify_only=True)
            self.assertEqual(path.read_bytes(), b'changed\n')
            path.write_bytes(before)
    def test_image_template_is_itself_pinned(self):
        self.write(P.TEMPLATE, b'new unreviewed runtime\n')
        with self.assertRaisesRegex(P.Refused, 'image template'): P.install(self.files)
        self.assertFalse(self.target().exists())
    def test_old_baseline_is_never_replaced_by_fresh_default(self):
        old = (FIXTURES/'dispatch-0.7.2.py').read_bytes()
        self.write(P.TARGET, old, 0o755); P.install(self.files)
        self.assertEqual(self.target().read_bytes(), old)
    def test_name_change_between_admission_and_publication_refuses(self):
        target = self.write(P.TARGET, FROZEN.read_bytes(), 0o755)
        real = self.files.publish
        def race(path, raw, mode, expected):
            if path == P.TARGET: target.write_bytes(b'changed after admission\n')
            return real(path, raw, mode, expected)
        with patch.object(self.files, 'publish', side_effect=race):
            with self.assertRaises(P.Refused): P.install(self.files)
        self.assertEqual(target.read_bytes(), b'changed after admission\n')
    def test_admitted_name_disappearing_before_publication_is_not_recreated(self):
        target = self.write(P.TARGET, FROZEN.read_bytes(), 0o755)
        real = self.files.publish
        def race(path, raw, mode, expected):
            if path == P.TARGET: target.unlink()
            return real(path, raw, mode, expected)
        with patch.object(self.files, 'publish', side_effect=race):
            with self.assertRaisesRegex(P.Refused, 'admission changed'): P.install(self.files)
        self.assertFalse(target.exists())

    def test_absent_name_appearing_before_publication_is_not_replaced_even_if_identical(self):
        real = self.files.publish
        def race(path, raw, mode, expected):
            if path == P.TARGET: self.write(path, raw, mode)
            return real(path, raw, mode, expected)
        with patch.object(self.files, 'publish', side_effect=race):
            with self.assertRaisesRegex(P.Refused, 'admission changed'): P.install(self.files)
        self.assertEqual(self.target().read_bytes(), FROZEN.read_bytes())

    def test_last_fsync_failure_is_failure_even_if_readback_would_match(self):
        P.install(self.files); old = self.target().read_bytes()
        real = P.os.fsync
        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode): raise OSError('durability unknown')
            return real(fd)
        with patch.object(P.os, 'fsync', side_effect=fail_directory):
            with self.assertRaises(OSError): P.install(self.files)
        self.assertEqual(self.target().read_bytes(), old)
        self.assertEqual(list(self.target().parent.glob('.update-policy-*')), [])
