"""Real released dispatcher baselines across forward boot and rollback; private files only."""
import hashlib
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import stat
import tempfile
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
