"""Root voice helper and store: fixed ops, the daemon's own validator, token credential 0600
(never read back), network drop-in, microphone master. Temp directories, no systemd."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


V = load('voice_policy_under_test', BASE / 'voice_policy.py')
H = load('voice_helper_under_test', BASE / 'voice-helper.py')
REAL_VALIDATOR = ROOT / 'services/lumenos-wakeword/lumenos_wakeword/config.py'
WAKE = load('wakeword_config_for_test', REAL_VALIDATOR)
SETTINGS = {'threshold': 0.3, 'bridge_url': 'http://192.168.1.50:8765/voice', 'start_timeout_s': 6.0, 'silence_ms': 1300}
TOKEN = 'synthetic-bridge-token-1234'


class Reload:
    def __init__(self):
        self.count = 0

    def daemon_reload(self):
        self.count += 1


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        original = V.S.directory

        def directory(path, owner=0, create=False):
            path = Path(path)
            if path != self.base and self.base not in path.parents:
                return original(path, owner, create)
            if create:
                path.mkdir(mode=0o700, parents=True, exist_ok=True)
            return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        patch = mock.patch.object(V.S, 'directory', directory)
        patch.start()
        self.addCleanup(patch.stop)
        (self.base / 'opt').mkdir()
        (self.base / 'opt/config.py').write_bytes(REAL_VALIDATOR.read_bytes())
        os.chmod(self.base / 'opt/config.py', 0o644)
        self.privacy = V.S.PrivacyPolicy(self.base / 'privacy', owner=os.getuid())
        self.privacy.set('microphone', True)
        self.reload = Reload()
        self.store = V.Store(config=self.base / 'etc/lumenos/wakeword.json', credential=self.base / 'credstore/lumenos-wakeword.bridge-token',
                             dropin=self.base / 'system/lumenos-wakeword.service.d/50-network.conf', validator=self.base / 'opt/config.py',
                             owner=os.getuid(), privacy=self.privacy, systemd=self.reload)

    def test_configure_writes_validated_config_token_and_dropin(self):
        self.assertEqual(self.store.status(), {'configured': False, 'settings': None, 'config_error': None, 'token_set': False, 'microphone_allowed': True})
        status = self.store.configure({'settings': SETTINGS, 'token': TOKEN})
        self.assertEqual((status['configured'], status['settings'], status['token_set']), (True, SETTINGS, True))
        self.assertNotIn(TOKEN, json.dumps(status))
        cfg = WAKE.load(self.base / 'etc/lumenos/wakeword.json')
        self.assertEqual((cfg['threshold'], cfg['bridge']['url'], cfg['bridge']['allow_plaintext'], cfg['notify']['backend'], cfg['collect']['enabled']),
                         (0.3, SETTINGS['bridge_url'], True, 'local', False))
        self.assertTrue(cfg['indicator']['required_for_listening'])
        token = self.base / 'credstore/lumenos-wakeword.bridge-token'
        self.assertEqual((token.read_text(), oct(token.stat().st_mode & 0o777)), (TOKEN + '\n', '0o600'))
        self.assertEqual(oct((self.base / 'etc/lumenos/wakeword.json').stat().st_mode & 0o777), '0o644')
        self.assertIn('IPAddressAllow=192.168.1.50\n', (self.base / 'system/lumenos-wakeword.service.d/50-network.conf').read_text())
        self.assertEqual(self.reload.count, 1)
        # Keep the token when omitted; clear it only on request.
        self.store.configure({'settings': {**SETTINGS, 'bridge_url': 'https://[fd00::5]:8443/voice'}})
        self.assertTrue(token.exists())
        self.assertIn('IPAddressAllow=fd00::5', (self.base / 'system/lumenos-wakeword.service.d/50-network.conf').read_text())
        self.assertFalse(WAKE.load(self.base / 'etc/lumenos/wakeword.json')['bridge']['allow_plaintext'])
        self.store.configure({'settings': SETTINGS, 'clear_token': True})
        self.assertFalse(token.exists())

    def test_microphone_blocked_and_daemon_validator_refusals_write_nothing(self):
        self.privacy.set('microphone', False)
        with self.assertRaisesRegex(V.ServiceError, 'voice_microphone_blocked'):
            self.store.configure({'settings': SETTINGS, 'token': TOKEN})
        self.privacy.set('microphone', True)
        strict = self.base / 'opt/config.py'
        os.chmod(strict, 0o644)
        strict.write_text(REAL_VALIDATOR.read_text() + '\n_original = validate\ndef validate(value):\n    raise ConfigError("refused for test")\n')
        with self.assertRaisesRegex(V.ServiceError, 'voice_config_invalid'):
            self.store.configure({'settings': SETTINGS, 'token': TOKEN})
        self.assertFalse((self.base / 'etc/lumenos/wakeword.json').exists())
        self.assertFalse((self.base / 'credstore/lumenos-wakeword.bridge-token').exists())
        os.chmod(strict, 0o666)
        with self.assertRaises(V.ServiceError):
            self.store.configure({'settings': SETTINGS})
        self.assertEqual(self.reload.count, 0)

    def test_field_shapes(self):
        for value in ({'settings': SETTINGS, 'token': 'short'}, {'settings': SETTINGS, 'token': TOKEN, 'clear_token': True},
                      {'settings': {**SETTINGS, 'extra': 1}}, {'settings': SETTINGS, 'path': '/etc/shadow'}, {}):
            with self.assertRaises(V.ServiceError):
                self.store.configure(value)

    def test_invalid_existing_config_is_reported_not_raised(self):
        path = self.base / 'etc/lumenos/wakeword.json'
        path.parent.mkdir(parents=True)
        path.write_text('{"schema":1,"unknown":true}')
        os.chmod(path, 0o644)
        self.assertEqual((self.store.status()['configured'], self.store.status()['config_error']), (False, 'voice_config_invalid'))


class Helper(unittest.TestCase):
    def test_decode_fixed_operations(self):
        self.assertEqual(H.decode(b'{"op":"status"}\n'), {'op': 'status'})
        self.assertEqual(H.decode(b'{"op":"configure","settings":{}}\n')['op'], 'configure')
        for raw in (b'{"op":"status"}', b'{"op":"status","x":1}\n', b'{"op":"start"}\n', b'{"op":"configure"}\n',
                    b'{"op":"status","op":"configure"}\n', b'{"op":"configure","settings":{},"path":"/x"}\n'):
            with self.assertRaises(H.V.ServiceError, msg=raw):
                H.decode(raw)

    def test_other_peer_refused(self):
        a, b = socket.socketpair()
        try:
            with mock.patch('sys.stdin'), mock.patch.object(H.os, 'dup', return_value=os.dup(b.fileno())), \
                 mock.patch.object(H.pwd, 'getpwnam', return_value=mock.Mock(pw_uid=os.getuid() + 1)), mock.patch.object(H.signal, 'alarm'):
                a.sendall(b'{"op":"status"}\n')
                H.main()
            self.assertEqual(json.loads(a.recv(4096)), {'ok': False, 'error': 'voice_peer_refused'})
        finally:
            a.close()
            b.close()


if __name__ == '__main__':
    unittest.main()
