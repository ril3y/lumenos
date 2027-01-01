"""Owner network edits against a disposable configuration and real Unix peer credentials."""
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest import mock

SERVER = Path(__file__).resolve().parents[1] / 'services/lumenos-control/server'
spec = importlib.util.spec_from_file_location('network_helper', SERVER / 'networks-helper.py')
H = importlib.util.module_from_spec(spec)
spec.loader.exec_module(H)
plan = H.P.plan
PEER = '192.168.3.2'
HOME = '192.168.1.0/24'
VPN = '192.168.3.0/24'


class Policy(unittest.TestCase):
    def test_preserves_all_current_ranges(self):
        entries = [HOME, VPN, PEER]
        for target in [VPN, PEER, PEER + '/32']:
            with self.assertRaisesRegex(ValueError, 'networks_current'):
                plan(entries, 'remove', target, PEER)
        self.assertEqual(plan(entries, 'remove', HOME, PEER), [VPN, PEER + '/32'])
        with self.assertRaisesRegex(ValueError, 'networks_current'):
            plan([HOME], 'add', VPN, PEER)

    def test_canonical_addresses(self):
        self.assertEqual(plan([VPN], 'add', 'fd00::5', PEER), [VPN, 'fd00::5/128'])
        self.assertEqual(plan([VPN], 'add', '10.0.0.1', PEER), [VPN, '10.0.0.1/32'])
        with self.assertRaisesRegex(ValueError, 'networks_duplicate'):
            plan([VPN, 'fd00::5'], 'add', 'fd00::5/128', PEER)
        with self.assertRaisesRegex(ValueError, 'networks_missing'):
            plan([VPN], 'remove', HOME, PEER)
        with self.assertRaisesRegex(ValueError, 'networks_limit'):
            plan([VPN] + ['10.0.0.' + str(i) for i in range(15)], 'add', HOME, PEER)

    def test_invalid(self):
        for arg in [False, [], {}, None, 1, '::/0', '0.0.0.0/0', '10.0.0.0/7', 'fd00::%eth0',
                    '192.168.3.1/24', '8.8.8.8', 'example.org', '10.0.0.0/255.0.0.0']:
            with self.subTest(arg=arg), self.assertRaisesRegex(ValueError, 'networks_invalid'):
                plan([VPN], 'add', arg, PEER)


class Helper(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fd = os.open(self.root, os.O_DIRECTORY)
        self.addCleanup(os.close, self.fd)
        self.path = self.root / H.CONFIG
        self.cfg = dict(bind='192.168.1.2', origin='https://192.168.1.2:8443', port=8443,
                        state='/state', cert='/cert', key='/key', auth_socket='/auth',
                        kiosk_socket='/kiosk', networks=[VPN])
        self.raw = json.dumps(self.cfg).encode()
        self.path.write_bytes(self.raw)
        self.path.chmod(0o644)
        self.request = dict(op='add', network=HOME, peer=PEER, revision=hashlib.sha256(self.raw).hexdigest())

    def edit(self):
        H.edit(self.fd, self.request, os.getuid())

    def test_atomic_replace_and_stale_revision(self):
        inode = self.path.stat().st_ino
        with mock.patch.object(os, 'fsync', wraps=os.fsync) as sync:
            self.edit()
            self.assertEqual(sync.call_count, 4)
        previous = self.root / 'control.json.previous'
        self.assertEqual(previous.read_bytes(), self.raw)
        self.assertEqual(previous.stat().st_mode & 0o7777, 0o644)
        self.assertNotEqual(inode, self.path.stat().st_ino)
        self.assertEqual(self.path.stat().st_mode & 0o7777, 0o644)
        self.assertEqual(json.loads(self.path.read_bytes()), {**self.cfg, 'networks': [VPN, HOME]})
        with self.assertRaisesRegex(ValueError, 'networks_stale'):
            self.edit()

    def test_inode_changed_during_edit(self):
        alt = self.root / 'other'
        alt.write_bytes(self.raw)

        def swap(*args):
            alt.replace(self.path)
            return plan(*args)
        with mock.patch.object(H.P, 'plan', side_effect=swap), self.assertRaisesRegex(ValueError, 'networks_stale'):
            self.edit()
        self.assertEqual(self.path.read_bytes(), self.raw)

    def test_refuse_failed_write(self):
        with mock.patch.object(os, 'fsync', side_effect=OSError), self.assertRaises(OSError):
            self.edit()
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertEqual(set(self.root.iterdir()), {self.path, self.root / '.control-networks.lock'})

    def test_refuse_invalid_config(self):
        raw = json.dumps(dict(self.cfg, bind='0.0.0.0')).encode()
        self.path.write_bytes(raw)
        self.request['revision'] = hashlib.sha256(raw).hexdigest()
        with self.assertRaises(ValueError):
            self.edit()
        self.assertEqual(self.path.read_bytes(), raw)

    def test_refuse_unsafe_file(self):
        self.path.chmod(0o666)
        with self.assertRaisesRegex(ValueError, 'networks_mode'):
            self.edit()
        self.path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, 'networks_mode'):
            self.edit()
        self.path.chmod(0o644)
        other = self.root / 'other'
        os.link(self.path, other)
        with self.assertRaises(H.S.ServiceError):
            self.edit()
        self.path.unlink()
        self.path.symlink_to(other)
        with self.assertRaises(OSError):
            self.edit()
        self.assertEqual(other.read_bytes(), self.raw)

    def test_busy_lock(self):
        lock = self.root / '.control-networks.lock'
        lock.touch(mode=0o600)
        with lock.open('rb') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.edit()
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.edit()

    def test_sandbox(self):
        service = (SERVER / 'lumenos-control-networks@.service').read_text().splitlines()
        for line in ['User=root', 'NoNewPrivileges=yes', 'CapabilityBoundingSet=',
                     'PrivateNetwork=yes', 'ProtectSystem=strict', 'RestrictAddressFamilies=AF_UNIX']:
            self.assertIn(line, service)
        self.assertEqual([s for s in service if s.startswith('ReadWritePaths=')], ['ReadWritePaths=/etc/lumenos'])
        listener = (SERVER / 'lumenos-control-networks.socket').read_text().splitlines()
        for line in ['SocketUser=root', 'SocketGroup=lumenos-control', 'SocketMode=0660', 'Accept=yes']:
            self.assertIn(line, listener)

    def test_lock_symlink(self):
        (self.root / '.control-networks.lock').symlink_to(self.path)
        with self.assertRaises(OSError):
            self.edit()

    def test_wire(self):
        raw = json.dumps(self.request).encode()
        self.assertEqual(H.decode(raw + b'\n'), self.request)
        for data in (raw, raw + b'\n\n', raw + b' ' * 1024 + b'\n',
                     b'{"peer":"10.0.0.1",' + raw[1:] + b'\n', b'{"password":"x",' + raw[1:] + b'\n'):
            with self.assertRaisesRegex(ValueError, 'networks_invalid'):
                H.decode(data)

    def test_peer(self):
        for allowed in [False, True]:
            reader, writer = socket.socketpair()
            with reader, writer, mock.patch.object(H.pwd, 'getpwnam') as user, mock.patch.object(H, 'apply') as edit:
                user.return_value.pw_uid = os.getuid() if allowed else os.getuid() + 1
                writer.sendall(json.dumps(self.request).encode() + b'\n')
                self.assertEqual(H.serve(reader)['ok'], allowed)
                self.assertEqual(edit.called, allowed)

    def test_home_network_protected_on_vpn(self):
        self.edit()
        data = self.path.read_bytes()
        self.request.update(op='remove', revision=hashlib.sha256(data).hexdigest())
        with self.assertRaisesRegex(ValueError, 'networks_home'):
            self.edit()
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual((self.root / 'control.json.previous').read_bytes(), self.raw)

    def test_backup_precedes_live_replace(self):
        rename = os.replace
        def fail_live(src, dest, **kwargs):
            if dest == H.CONFIG:
                self.assertEqual((self.root / 'control.json.previous').read_bytes(), self.raw)
                raise OSError('write failed')
            rename(src, dest, **kwargs)
        with mock.patch.object(os, 'replace', side_effect=fail_live), self.assertRaises(OSError):
            self.edit()
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertEqual((self.root / 'control.json.previous').read_bytes(), self.raw)

    def test_lock_permissions(self):
        lock = self.root / '.control-networks.lock'
        lock.touch()
        lock.chmod(0o644)
        with self.assertRaises(H.S.ServiceError):
            self.edit()

    def test_revalidate_after_edit(self):
        with mock.patch.object(H.P, 'plan', return_value=[]), self.assertRaises(ValueError):
            self.edit()
        self.assertEqual(self.path.read_bytes(), self.raw)

    def test_socket_ordered_and_optional(self):
        lines = (SERVER / 'lumenos-control.service').read_text().splitlines()
        for key in ('Wants', 'After', 'Requires'):
            units = next(line.split('=', 1)[1].split() for line in lines if line.startswith(key + '='))
            self.assertEqual('lumenos-control-networks.socket' in units, key != 'Requires')
