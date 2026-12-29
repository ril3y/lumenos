"""Protected policy file tests on a synthetic root; no actual /etc mutations."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / 'services/lumenos-update' / (name + '.py'))
    value = importlib.util.module_from_spec(spec)
    sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


P = module('developer_policy')
S = module('developer_store')


class DeveloperStore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pki = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.pki.cleanup)
        folder = Path(cls.pki.name)
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ed25519', '-nodes',
                        '-subj', '/CN=Synthetic store test CA', '-days', '1',
                        '-addext', 'basicConstraints=critical,CA:TRUE',
                        '-keyout', str(folder / 'ca.key'), '-out', str(folder / 'ca.pem')],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        cls.pem = (folder / 'ca.pem').read_text()
        cls.ca_sha = hashlib.sha256(P.ssl.PEM_cert_to_DER_cert(cls.pem)).hexdigest()
        import base64
        cls.key = 'ssh-ed25519 ' + base64.b64encode(
            b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes([3]) * 32).decode()

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.root.chmod(0o700)
        (self.root / 'etc').mkdir(mode=0o700)
        self.base = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        self.addCleanup(os.close, self.base)
        self.folder = self.root / 'etc/lumenos'
        self.path = self.folder / 'developer.json'

    def store(self):
        return S.Store(P, base=self.base, owner=os.geteuid())

    def desired(self, enabled=True):
        return {'enabled': enabled, 'components': {'ui': {
            'url': 'https://dev.example:8443/ui-dev.json', 'key': self.key,
            'ca': {'pem': self.pem, 'sha256': self.ca_sha}}, 'os': None}}

    def create(self):
        with self.store() as store:
            return store.save(self.desired(), 0)

    def test_missing_settings_is_off_and_does_not_create_anything(self):
        with self.store() as store:
            result = store.load()
            self.assertFalse(result.policy.enabled)
            self.assertEqual(result.policy.revision, 0)
            self.assertIsNone(result.raw_sha256)
        self.assertFalse(self.folder.exists())

    def test_valid_save_readback_private_mode_and_root_revision(self):
        with self.store() as store:
            first = store.save(self.desired(), 0)
            self.assertEqual(first.policy.revision, 1)
            self.assertEqual(store.load(), first)
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            original_stat = self.path.stat()
            same = store.save(self.desired(), 1)
            self.assertEqual(same, first)
            self.assertEqual(self.path.stat().st_ino, original_stat.st_ino)
            self.assertEqual(self.path.stat().st_mtime_ns, original_stat.st_mtime_ns)
            with self.assertRaisesRegex(S.StoreError, 'revision conflict'):
                store.save(self.desired(False), 0)
            disabled = store.save(self.desired(False), 1)
            self.assertEqual(disabled.policy.revision, 2)
            self.assertFalse(disabled.policy.enabled)
            self.assertIsNotNone(disabled.policy.endpoints[0])
            with self.assertRaisesRegex(S.StoreError, 'changed during'):
                store.check(first)
            store.check(disabled)

    def test_invalid_proposals_do_not_create_directories_or_replace_policy(self):
        with self.store() as store:
            for value in [{}, {'enabled': 1, 'components': {'ui': None, 'os': None}},
                          dict(self.desired(), revision=900)]:
                with self.assertRaises(P.PolicyError):
                    store.save(value, 0)
                self.assertFalse(self.folder.exists())
            first = store.save(self.desired(), 0)
            invalid = self.desired(); invalid['components']['ui']['url'] = 'http://dev.example/x'
            with self.assertRaises(P.PolicyError):
                store.save(invalid, 1)
            self.assertEqual(store.load(), first)

    def test_no_follow_hardlink_fifo_and_mode_refusals_are_bounded(self):
        self.create()
        original = self.path.read_bytes()
        for kind in ['symlink', 'hardlink', 'fifo', 'directory', 'shared']:
            with self.subTest(kind=kind):
                self.path.unlink()
                extra = self.folder / 'other'
                if kind == 'symlink':
                    extra.write_bytes(original); extra.chmod(0o600); self.path.symlink_to('other')
                elif kind == 'hardlink':
                    extra.write_bytes(original); extra.chmod(0o600); os.link(extra, self.path)
                elif kind == 'fifo':
                    os.mkfifo(self.path, 0o600)
                elif kind == 'directory':
                    self.path.mkdir(mode=0o700)
                else:
                    self.path.write_bytes(original); self.path.chmod(0o640)
                with self.store() as store, self.assertRaises(S.StoreError):
                    store.load()
                if self.path.is_dir(): self.path.rmdir()
                else: self.path.unlink()
                extra.unlink(missing_ok=True)
                self.path.write_bytes(original); self.path.chmod(0o600)

    def test_unsafe_parent_and_symlinked_chain_refuse(self):
        self.create()
        self.folder.chmod(0o777)
        with self.store() as store, self.assertRaises(S.StoreError):
            store.load()
        self.folder.chmod(0o700)
        moved = self.root / 'elsewhere'
        self.folder.rename(moved); self.folder.symlink_to(moved)
        with self.store() as store, self.assertRaises((S.StoreError, OSError)):
            store.load()
        with self.assertRaises(S.StoreError):
            S.Store(P, base=self.base, owner=os.geteuid() + 1)

    def test_replace_failure_preserves_old_file_and_removes_owned_temporary(self):
        first = self.create()
        before = self.path.read_bytes()
        with self.store() as store, mock.patch.object(S.os, 'replace', side_effect=OSError('synthetic failure')):
            with self.assertRaises(OSError):
                store.save(self.desired(False), 1)
            self.assertEqual(store.load(), first)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ['.developer.lock', 'developer.json'])

    def test_stale_snapshot_and_foreign_lock_are_not_accepted_or_modified(self):
        first = self.create()
        self.path.write_bytes(self.path.read_bytes() + b' ')
        with self.store() as store, self.assertRaises(S.StoreError):
            store.check(first)
        lock = self.folder / S.LOCK
        lock.unlink(); victim = self.folder / 'foreign'; victim.write_bytes(b'leave alone')
        victim.chmod(0o600); lock.symlink_to(victim.name)
        with self.store() as store, self.assertRaises(S.StoreError):
            store.save(self.desired(False), 1)
        self.assertEqual(victim.read_bytes(), b'leave alone')

    def test_live_lock_blocks_another_settings_write(self):
        self.create()
        with self.store() as store, store._walk() as directory, store._lock(directory):
            with self.assertRaisesRegex(S.StoreError, 'busy'):
                store.save(self.desired(False), 1)

    def test_store_descriptors_close_after_success_and_failure(self):
        self.create()

        def held():
            count = 0
            for path in Path('/proc/self/fd').iterdir():
                try:
                    count += os.readlink(path).startswith(str(self.root))
                except FileNotFoundError:
                    pass
            return count

        before = held()
        for _ in range(4):
            with self.store() as store:
                store.load()
            self.assertEqual(held(), before)
            self.path.chmod(0o644)
            with self.store() as store, self.assertRaises(S.StoreError):
                store.load()
            self.path.chmod(0o600)
            self.assertEqual(held(), before)


if __name__ == '__main__':
    unittest.main()
