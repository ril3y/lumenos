"""Fixed image source loading: synthetic root, no host mutation or bytecode trust."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import py_compile
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'services/lumenos-update'
loader = importlib.machinery.SourceFileLoader('developer_loader_updater', str(SOURCE / 'lumenos-update'))
spec = importlib.util.spec_from_loader(loader.name, loader)
U = importlib.util.module_from_spec(spec); loader.exec_module(U)


class DeveloperLoader(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(); self.addCleanup(work.cleanup)
        self.root = Path(work.name); self.root.chmod(0o700)
        self.libs = self.root / 'usr/local/lib/lumenos-update'
        self.libs.mkdir(parents=True, mode=0o755)
        for parent in (self.root/'usr', self.root/'usr/local', self.root/'usr/local/lib'):
            parent.chmod(0o755)
        for name in U.DEVELOPER_LIBRARIES:
            shutil.copyfile(SOURCE / (name + '.py'), self.libs / (name + '.py'))
            (self.libs / (name + '.py')).chmod(0o644)
        self.fd = os.open(self.root, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        self.addCleanup(os.close, self.fd)

    def load(self, **kwargs):
        return U._image_developer_modules(base=self.fd, owner=kwargs.get('owner', os.geteuid()))

    def test_real_modules_from_owned_sources_ignore_same_size_timestamp_cache(self):
        path = self.libs / 'developer_policy.py'
        original = path.read_bytes(); info = path.stat()
        stale = b'raise RuntimeError("STALE PYC EXECUTED")\n'
        path.write_bytes(stale + b' ' * (len(original) - len(stale)))
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        cache = path.parent / "__pycache__"
        cache.mkdir()
        import sys
        py_compile.compile(str(path), cfile=str(cache / (path.stem + "." + sys.implementation.cache_tag + ".pyc")), doraise=True)
        path.write_bytes(original)
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        P, S, T, R = self.load()[:4]
        self.assertFalse(P.off().enabled)
        self.assertTrue(S.Store and T.Verifier and R.Context)

    def test_root_context_reads_stable_signers_through_protected_chain(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        P, S, T, R = self.load()[:4]
        share = self.root / 'usr/share/lumenos/update'
        share.mkdir(parents=True)
        for parent in (self.root/'usr/share', self.root/'usr/share/lumenos', share): parent.chmod(0o755)
        signer = share/'allowed_signers'
        original = (SOURCE/'allowed_signers').read_bytes()
        signer.write_bytes(original); signer.chmod(0o644)
        factory = SimpleNamespace(Store=lambda policy: S.Store(policy, base=self.fd, owner=os.geteuid()))
        with patch.object(U, '_image_developer_modules', return_value=(P, factory, T, R)):
            context = U._developer_context('ui', 'https://stable.example/ui-stable.json', None,
                                           '/usr/share/lumenos/update/allowed_signers')
            try:
                self.assertFalse(context.manual_only)
                self.assertEqual(context.signers, original)
            finally: context.store.close()
            signer.unlink(); signer.symlink_to(self.libs/'developer_policy.py')
            with self.assertRaises(U.UpdateError):
                U._developer_context('ui', 'https://stable.example/ui-stable.json', None,
                                      '/usr/share/lumenos/update/allowed_signers')

    def test_missing_unsafe_sources_and_directory_are_refused_before_execution(self):
        path = self.libs / 'developer_runtime.py'
        raw = path.read_bytes()
        for kind in ('missing', 'symlink', 'hardlink', 'fifo', 'directory', 'writable'):
            with self.subTest(kind=kind):
                path.unlink()
                if kind == 'symlink': path.symlink_to(self.libs / 'developer_policy.py')
                elif kind == 'hardlink': os.link(self.libs / 'developer_policy.py', path)
                elif kind == 'fifo': os.mkfifo(path)
                elif kind == 'directory': path.mkdir()
                elif kind == 'writable': path.write_bytes(raw); path.chmod(0o666)
                with self.assertRaises(U.UpdateError): self.load()
                if path.is_dir(): path.rmdir()
                elif path.exists() or path.is_symlink(): path.unlink()
                path.write_bytes(raw); path.chmod(0o644)
        self.libs.chmod(0o777)
        with self.assertRaises(U.UpdateError): self.load()
        self.libs.chmod(0o755)
        with self.assertRaises(U.UpdateError): self.load(owner=os.geteuid()+1)

    def test_sources_are_all_checked_before_any_execution_and_fds_close(self):
        marker = self.root / 'executed'
        (self.libs / 'developer_policy.py').write_text('open(%r,"w").close()\n' % str(marker))
        (self.libs / 'developer_runtime.py').chmod(0o666)
        before = set(os.listdir('/proc/self/fd'))
        for _ in range(3):
            with self.assertRaises(U.UpdateError): self.load()
        self.assertFalse(marker.exists())
        self.assertEqual(before, set(os.listdir('/proc/self/fd')))
