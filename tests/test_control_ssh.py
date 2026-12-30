"""Owner SSH-key management: strict key parsing, the authorized_keys store, the helper's request
checks and the owner routes (session, CSRF, password re-entry, audit). Real keys from ssh-keygen;
no sshd, systemd or real home directory."""
import base64
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
sys.path.insert(0, str(BASE))
import runtime as R  # noqa: E402


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, BASE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P = load('test_ssh_policy', 'ssh_policy.py')
H = load('test_ssh_helper', 'ssh-helper.py')
KEYGEN = shutil.which('ssh-keygen')


def wire(*parts):
    return b''.join(struct.pack('>I', len(p)) + p for p in parts)


def line_for(kind, blob, comment=''):
    return kind + ' ' + base64.b64encode(blob).decode() + (' ' + comment if comment else '')


class Keys:
    """Real public keys made once per test run."""
    _made = None

    @classmethod
    def get(cls):
        if cls._made is None:
            folder = tempfile.mkdtemp()
            made = {}
            for name, args in (('ed', ['-t', 'ed25519']), ('ed2', ['-t', 'ed25519']), ('ec', ['-t', 'ecdsa', '-b', '256']),
                               ('rsa3072', ['-t', 'rsa', '-b', '3072']), ('rsa2048', ['-t', 'rsa', '-b', '2048'])):
                path = os.path.join(folder, name)
                subprocess.run([KEYGEN, '-q', '-N', '', '-C', name + '@test', '-f', path] + args, check=True)
                made[name] = Path(path + '.pub').read_text().strip()
            shutil.rmtree(folder)
            cls._made = made
        return cls._made


@unittest.skipUnless(KEYGEN, 'ssh-keygen required')
class Parse(unittest.TestCase):
    def test_modern_keys_parse_with_the_fingerprint_ssh_keygen_prints(self):
        for name in ('ed', 'ec', 'rsa3072'):
            line = Keys.get()[name]
            key = P.parse_key(line)
            self.assertEqual(key['line'], line)
            self.assertEqual(key['comment'], name + '@test')
            printed = subprocess.run([KEYGEN, '-l', '-E', 'sha256', '-f', '-'], input=line.encode(), capture_output=True, check=True)
            self.assertEqual(printed.stdout.split()[1].decode(), key['fingerprint'])
        self.assertEqual(P.parse_key(Keys.get()['rsa3072'])['bits'], 3072)
        self.assertEqual(P.parse_key(Keys.get()['ed'])['label'], 'Ed25519')

    def test_small_rsa_is_refused_for_logins_but_readable_as_a_host_key(self):
        with self.assertRaises(P.SshError) as caught:
            P.parse_key(Keys.get()['rsa2048'])
        self.assertEqual(str(caught.exception), 'ssh_key_too_weak')
        self.assertEqual(P.parse_key(Keys.get()['rsa2048'], minimum=False)['bits'], 2048)

    def test_refusals_have_stable_codes(self):
        ed = Keys.get()['ed']
        kind, b64, _ = ed.split(' ', 2)
        blob = base64.b64decode(b64)
        cases = [
            ('ssh-dss ' + b64, 'ssh_key_type_refused'),
            ('-----BEGIN OPENSSH PRIVATE KEY-----', 'ssh_key_type_refused'),
            ('from="10.0.0.1" ' + ed, 'ssh_key_options_refused'),
            ('command="/bin/sh" ' + ed, 'ssh_key_options_refused'),
            (kind, 'ssh_key_invalid'),
            (kind + ' ' + b64[:-4], 'ssh_key_invalid'),
            (kind + ' ' + b64 + '=', 'ssh_key_invalid'),
            (kind + ' !!!!', 'ssh_key_invalid'),
            (line_for('ssh-ed25519', blob + b'\x00'), 'ssh_key_invalid'),
            (line_for('ssh-ed25519', wire(b'ssh-ed25519', b'\x01' * 31)), 'ssh_key_invalid'),
            (line_for('ssh-ed25519', wire(b'ssh-rsa', b'\x01' * 32)), 'ssh_key_invalid'),
            (line_for('ecdsa-sha2-nistp256', wire(b'ecdsa-sha2-nistp256', b'nistp384', b'\x04' + b'\x01' * 64)), 'ssh_key_invalid'),
            (line_for('ssh-rsa', wire(b'ssh-rsa', b'\x01\x00\x01', b'\x80' + b'\x01' * 400)), 'ssh_key_invalid'),
            (line_for('ssh-rsa', wire(b'ssh-rsa', b'\x02', b'\x7f' + b'\x01' * 400)), 'ssh_key_invalid'),
            (ed + '\nssh-ed25519 ' + b64, 'ssh_key_invalid'),
            (ed.replace('@test', '@tést'), 'ssh_key_comment_invalid'),
            (kind + ' ' + b64 + ' ' + 'x' * 129, 'ssh_key_comment_invalid'),
            ('', 'ssh_key_invalid'),
            ('ssh-ed25519 ' + 'A' * (P.MAX_LINE + 1), 'ssh_key_invalid'),
        ]
        for line, code in cases:
            with self.subTest(line=line[:40]):
                with self.assertRaises(P.SshError) as caught:
                    P.parse_key(line)
                self.assertEqual(str(caught.exception), code)
        with self.assertRaises(P.SshError):
            P.parse_key(None)

    def test_comment_spaces_are_kept_and_outer_whitespace_trimmed(self):
        kind, b64, _ = Keys.get()['ed'].split(' ', 2)
        key = P.parse_key('  ' + kind + ' ' + b64 + ' my laptop  \n')
        self.assertEqual(key['line'], kind + ' ' + b64 + ' my laptop')
        self.assertEqual(P.parse_key(kind + ' ' + b64)['comment'], '')


@unittest.skipUnless(KEYGEN, 'ssh-keygen required')
class StoreFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / 'mirror'
        self.home.mkdir(mode=0o755)
        self.etc = Path(self.tmp.name) / 'etc-ssh'
        self.etc.mkdir()
        self.store = P.Store(self.home, etc_ssh=self.etc, keygen=KEYGEN)

    def tearDown(self):
        self.tmp.cleanup()

    def keys_file(self):
        return self.home / '.ssh' / 'authorized_keys'

    def test_status_without_ssh_dir_creates_nothing(self):
        status = self.store.status()
        self.assertEqual((status['keys'], status['other_lines'], status['account']), ([], 0, 'mirror'))
        self.assertFalse((self.home / '.ssh').exists())

    def test_add_creates_private_dir_and_file_then_refuses_duplicates(self):
        ed = Keys.get()['ed']
        result = self.store.add(ed)
        self.assertEqual(result['changed']['fingerprint'], P.parse_key(ed)['fingerprint'])
        self.assertEqual(self.keys_file().read_text(), ed + '\n')
        self.assertEqual(os.stat(self.home / '.ssh').st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(self.keys_file()).st_mode & 0o777, 0o600)
        self.assertNotIn('line', result['changed'])
        self.assertNotIn(ed.split()[1], json.dumps(result))
        with self.assertRaises(P.SshError) as caught:
            self.store.add(ed.rsplit(' ', 1)[0] + ' renamed')
        self.assertEqual(str(caught.exception), 'ssh_key_exists')

    def test_unmanaged_lines_are_preserved_byte_for_byte(self):
        (self.home / '.ssh').mkdir(mode=0o700)
        original = ['# set up by hand', '', 'from="10.0.0.0/8" ' + Keys.get()['ec'], Keys.get()['ed'], 'garbage line']
        self.keys_file().write_text('\n'.join(original) + '\n')
        os.chmod(self.keys_file(), 0o600)
        status = self.store.status()
        self.assertEqual([k['comment'] for k in status['keys']], ['ed@test'])
        self.assertEqual(status['other_lines'], 3)
        self.store.add(Keys.get()['ed2'])
        self.assertEqual(self.keys_file().read_text(), '\n'.join(original + [Keys.get()['ed2']]) + '\n')
        self.store.remove(P.parse_key(Keys.get()['ed'])['fingerprint'])
        kept = [line for line in original if line != Keys.get()['ed']] + [Keys.get()['ed2']]
        self.assertEqual(self.keys_file().read_text(), '\n'.join(kept) + '\n')

    def test_last_key_needs_confirmation_and_unknown_key_is_not_found(self):
        self.store.add(Keys.get()['ed'])
        fp = P.parse_key(Keys.get()['ed'])['fingerprint']
        for value, code in ((P.parse_key(Keys.get()['ec'])['fingerprint'], 'ssh_key_not_found'), (fp, 'ssh_last_key'),
                            ('SHA256:short', 'ssh_fields_invalid')):
            with self.assertRaises(P.SshError) as caught:
                self.store.remove(value)
            self.assertEqual(str(caught.exception), code)
        with self.assertRaises(P.SshError):
            self.store.remove(fp, confirm_last=1)
        self.assertEqual(self.store.remove(fp, confirm_last=True)['keys'], [])
        self.assertEqual(self.keys_file().read_text(), '')

    def test_limit(self):
        store = P.Store(self.home, etc_ssh=self.etc, keygen=KEYGEN, limit=1)
        store.add(Keys.get()['ed'])
        with self.assertRaises(P.SshError) as caught:
            store.add(Keys.get()['ed2'])
        self.assertEqual(str(caught.exception), 'ssh_key_limit')

    def test_a_write_the_next_read_would_refuse_is_never_published(self):
        (self.home / '.ssh').mkdir(mode=0o700)
        filler = '# ' + 'x' * (P.MAX_FILE - 40) + '\n'
        self.keys_file().write_text(filler)
        os.chmod(self.keys_file(), 0o600)
        with self.assertRaises(P.SshError) as caught:
            self.store.add(Keys.get()['ed'])
        self.assertEqual(str(caught.exception), 'ssh_keys_full')
        self.assertEqual(self.keys_file().read_text(), filler)
        self.assertEqual(sorted(p.name for p in (self.home / '.ssh').iterdir()), ['.lumenos-ssh.lock', 'authorized_keys'])
        self.assertEqual(self.store.status()['other_lines'], 1)

    def test_links_and_loose_permissions_are_refused(self):
        target = Path(self.tmp.name) / 'elsewhere'
        target.mkdir(mode=0o700)
        os.symlink(target, self.home / '.ssh')
        with self.assertRaises(P.SshError) as caught:
            self.store.add(Keys.get()['ed'])
        self.assertEqual(str(caught.exception), 'ssh_home_untrusted')
        self.assertEqual(list(target.iterdir()), [])
        os.unlink(self.home / '.ssh')
        (self.home / '.ssh').mkdir(mode=0o700)
        victim = Path(self.tmp.name) / 'victim'
        victim.write_text('do not touch\n')
        os.symlink(victim, self.keys_file())
        with self.assertRaises(P.SshError):
            self.store.add(Keys.get()['ed'])
        self.assertEqual(victim.read_text(), 'do not touch\n')
        os.unlink(self.keys_file())
        os.link(victim, self.keys_file())
        with self.assertRaises(P.SshError):
            self.store.status()
        os.unlink(self.keys_file())
        os.chmod(self.home / '.ssh', 0o777)
        with self.assertRaises(P.SshError):
            self.store.add(Keys.get()['ed'])
        os.chmod(self.home / '.ssh', 0o700)
        os.chmod(self.home, 0o777)
        with self.assertRaises(P.SshError):
            self.store.status()

    def test_wrong_owner_is_refused(self):
        store = P.Store(self.home, uid=os.getuid() + 1, etc_ssh=self.etc, keygen=KEYGEN)
        with self.assertRaises(P.SshError) as caught:
            store.status()
        self.assertEqual(str(caught.exception), 'ssh_home_untrusted')

    def test_unreadable_file_is_never_rewritten(self):
        (self.home / '.ssh').mkdir(mode=0o700)
        self.keys_file().write_bytes(b'\xff\xfe not utf-8\n')
        os.chmod(self.keys_file(), 0o600)
        with self.assertRaises(P.SshError) as caught:
            self.store.add(Keys.get()['ed'])
        self.assertEqual(str(caught.exception), 'ssh_keys_unreadable')
        self.assertEqual(self.keys_file().read_bytes(), b'\xff\xfe not utf-8\n')

    def test_keygen_disagreement_refuses_the_key(self):
        store = P.Store(self.home, etc_ssh=self.etc, keygen='/bin/false')
        with self.assertRaises(P.SshError) as caught:
            store.add(Keys.get()['ed'])
        self.assertEqual(str(caught.exception), 'ssh_key_invalid')
        self.assertFalse(self.keys_file().exists())

    def test_host_keys_come_from_public_files_only(self):
        (self.etc / 'ssh_host_ed25519_key.pub').write_text(Keys.get()['ed'] + '\n')
        (self.etc / 'ssh_host_rsa_key.pub').write_text(Keys.get()['rsa2048'] + '\n')
        (self.etc / 'ssh_host_ecdsa_key.pub').write_text('not a key\n')
        (self.etc / 'ssh_host_ed25519_key').write_text('PRIVATE\n')
        rows = self.store.status()['host_keys']
        self.assertEqual([r['kind'] for r in rows], ['ssh-ed25519', 'ssh-rsa'])
        self.assertEqual(rows[0]['fingerprint'], P.parse_key(Keys.get()['ed'])['fingerprint'])


@unittest.skipUnless(KEYGEN, 'ssh-keygen required')
class Helper(unittest.TestCase):
    # The helper loads its own copy of the policy module: refusals are that copy's SshError.
    def test_requests_need_exact_fields(self):
        good = [{'op': 'status'}, {'op': 'add', 'key': 'x'}, {'op': 'remove', 'fingerprint': 'f', 'confirm_last': False}]
        for value in good:
            self.assertEqual(H.decode((json.dumps(value) + '\n').encode()), value)
        bad = [b'{"op":"status"}', b'{"op":"status"}\n\n', b'[]\n', b'nope\n', b'{"op":"shell"}\n',
               b'{"op":[]}\n', b'{"op":{}}\n', b'{"op":null}\n',
               b'{"op":"status","extra":1}\n', b'{"op":"add"}\n', b'{"op":"remove","fingerprint":"f"}\n']
        for raw in bad:
            with self.assertRaises(H.P.SshError):
                H.decode(raw)

    def test_handle_dispatches_and_type_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder) / 'mirror'
            home.mkdir(mode=0o755)
            store = H.P.Store(home, etc_ssh=Path(folder), keygen=KEYGEN)
            with self.assertRaises(H.P.SshError):
                H.handle({'op': 'add', 'key': 7}, store)
            self.assertEqual(len(H.handle({'op': 'add', 'key': Keys.get()['ed']}, store)['keys']), 1)
            self.assertEqual(H.handle({'op': 'status'}, store)['keys'][0]['comment'], 'ed@test')

    def test_unit_runs_as_mirror_without_privilege(self):
        unit = (BASE / 'lumenos-control-ssh@.service').read_text()
        for line in ('User=mirror', 'NoNewPrivileges=yes', 'CapabilityBoundingSet=', 'PrivateNetwork=yes',
                     'RestrictAddressFamilies=AF_UNIX', 'ProtectSystem=strict', 'ReadWritePaths=/home/mirror'):
            self.assertIn(line + '\n', unit)
        self.assertNotIn('User=root', unit)
        sock = (BASE / 'lumenos-control-ssh.socket').read_text()
        for line in ('ListenStream=/run/lumenos-control-ssh.sock', 'SocketGroup=lumenos-control', 'SocketMode=0660', 'Accept=yes'):
            self.assertIn(line + '\n', sock)


class Auth:
    async def check(self, password=None):
        return 'epoch' if password in (None, 'right') else None


class Backend:
    def __init__(self):
        self.calls = []
        self.error = None

    async def request(self, value):
        self.calls.append(value)
        if self.error:
            # The routes module's own policy copy, so its handler sees its own SshError class.
            raise sys.modules['lumenos_ssh_routes'].P.SshError(self.error)
        return {'keys': [], 'other_lines': 0, 'host_keys': [], 'account': 'mirror'}


@unittest.skipUnless(KEYGEN, 'ssh-keygen required')
class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.backend = Backend()
        self.control = R.Control(Path(self.tmp.name), auth=Auth(), clock=lambda: 1000., utc=lambda: 2000000000.)
        self.origin = 'https://mirror.test:8443'
        self.headers = {'Host': 'mirror.test:8443', 'Origin': self.origin}
        app = R.create_app(self.control, origin=self.origin, networks=['127.0.0.0/8'], ssh_client=self.backend)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.control.close()
        self.tmp.cleanup()

    async def login(self):
        r = await self.client.post('/owner/login', json={'password': 'right'}, headers=self.headers)
        v = await r.json()
        self.assertEqual(r.status, 200)
        return {**self.headers, 'Cookie': r.headers['Set-Cookie'].split(';')[0], 'X-CSRF-Token': v['csrf']}

    async def post(self, path, body, headers):
        r = await self.client.post(path, json=body, headers=headers)
        return r.status, await r.json()

    def audit_rows(self):
        return self.control.tokens.db.execute('SELECT * FROM audit').fetchall()

    async def test_agents_and_missing_sessions_get_nothing(self):
        for method, path, body in (('GET', '/owner/ssh', None), ('POST', '/owner/ssh/keys', {'key': Keys.get()['ed'], 'password': 'right'}),
                                   ('POST', '/owner/ssh/keys/remove', {'fingerprint': 'SHA256:' + 'A' * 43, 'password': 'right'})):
            r = await self.client.request(method, path, json=body, headers={**self.headers, 'Authorization': 'Bearer a-key'})
            self.assertEqual(r.status, 401)
        self.assertEqual(self.backend.calls, [])

    async def test_read_is_same_origin_owner_only(self):
        h = await self.login()
        r = await self.client.get('/owner/ssh', headers={k: v for k, v in h.items() if k != 'Origin'})
        self.assertEqual(r.status, 403)
        r = await self.client.get('/owner/ssh', headers=h)
        self.assertEqual((r.status, r.headers['Cache-Control']), (200, 'no-store'))
        self.assertEqual(self.backend.calls, [{'op': 'status'}])

    async def test_add_needs_csrf_password_and_sends_only_the_canonical_key(self):
        h = await self.login()
        ed = Keys.get()['ed']
        for bad in ({k: v for k, v in h.items() if k != 'X-CSRF-Token'}, {**h, 'Origin': 'https://evil.test'}):
            status, _ = await self.post('/owner/ssh/keys', {'key': ed, 'password': 'right'}, bad)
            self.assertEqual(status, 403)
        status, value = await self.post('/owner/ssh/keys', {'key': ed}, h)
        self.assertEqual((status, value['error']), (400, 'ssh_fields_invalid'))
        status, _ = await self.post('/owner/ssh/keys', {'key': ed, 'password': 'wrong'}, h)
        self.assertEqual(status, 401)
        self.assertEqual(self.backend.calls, [])
        status, _ = await self.post('/owner/ssh/keys', {'key': '  ' + ed + '  ', 'password': 'right'}, h)
        self.assertEqual(status, 200)
        self.assertEqual(self.backend.calls, [{'op': 'add', 'key': ed}])
        rows = str(self.audit_rows())
        self.assertIn('ssh:add:' + P.parse_key(ed)['fingerprint'], rows)
        self.assertNotIn(ed.split()[1], rows)
        self.assertNotIn('right', rows)

    async def test_bad_keys_are_refused_before_the_password_or_helper(self):
        h = await self.login()
        for key, code in (('ssh-dss AAAA', 'ssh_key_type_refused'), (Keys.get()['rsa2048'], 'ssh_key_too_weak'),
                          ('command="x" ' + Keys.get()['ed'], 'ssh_key_options_refused'), ('x' * (P.MAX_LINE + 1), 'ssh_fields_invalid')):
            status, value = await self.post('/owner/ssh/keys', {'key': key, 'password': 'wrong'}, h)
            self.assertEqual((status, value['error']), (400, code))
        self.assertEqual(self.backend.calls, [])

    async def test_remove_fields_confirmation_and_error_mapping(self):
        h = await self.login()
        fp = P.parse_key(Keys.get()['ed'])['fingerprint']
        for body in ({'fingerprint': fp}, {'fingerprint': 'SHA256:x', 'password': 'right'},
                     {'fingerprint': fp, 'password': 'right', 'confirm_last': 'yes'},
                     {'fingerprint': fp, 'password': 'right', 'unit': 'ssh'}):
            status, _ = await self.post('/owner/ssh/keys/remove', body, h)
            self.assertIn(status, (400, 401))
        self.assertEqual(self.backend.calls, [])
        for error, want in (('ssh_last_key', 409), ('ssh_key_not_found', 404), ('ssh_home_untrusted', 503)):
            self.backend.error = error
            status, value = await self.post('/owner/ssh/keys/remove', {'fingerprint': fp, 'password': 'right'}, h)
            self.assertEqual((status, value['error']), (want, error))
        self.backend.error = None
        status, _ = await self.post('/owner/ssh/keys/remove', {'fingerprint': fp, 'password': 'right', 'confirm_last': True}, h)
        self.assertEqual(status, 200)
        self.assertEqual(self.backend.calls[-1], {'op': 'remove', 'fingerprint': fp, 'confirm_last': True})
        self.assertEqual(self.backend.calls[0]['confirm_last'], False)
        self.assertIn('ssh.failed', str(self.audit_rows()))

    async def test_audit_failure_refuses_before_any_change(self):
        h = await self.login()
        with mock.patch.object(self.control.tokens, 'audit', side_effect=OSError('full')):
            status, value = await self.post('/owner/ssh/keys', {'key': Keys.get()['ed'], 'password': 'right'}, h)
        self.assertEqual((status, value['error']), (503, 'ssh_audit_unavailable'))
        self.assertEqual(self.backend.calls, [])

    async def test_a_made_change_whose_record_fails_is_reported_as_made(self):
        h = await self.login()
        real = self.control.tokens.audit

        def audit(utc, event, subject=''):
            if event == 'ssh.changed':
                raise OSError('full')
            return real(utc, event, subject)

        with mock.patch.object(self.control.tokens, 'audit', side_effect=audit):
            status, value = await self.post('/owner/ssh/keys', {'key': Keys.get()['ed'], 'password': 'right'}, h)
        self.assertEqual((status, value.get('audit_recorded')), (200, False))
        self.assertEqual(len(self.backend.calls), 1)
        status, value = await self.post('/owner/ssh/keys', {'key': Keys.get()['ed2'], 'password': 'right'}, h)
        self.assertEqual(status, 200)
        self.assertNotIn('audit_recorded', value)

    async def test_routes_documented(self):
        r = await self.client.get('/openapi.json', headers=self.headers)
        paths = (await r.json())['paths']
        for path in ('/owner/ssh', '/owner/ssh/keys', '/owner/ssh/keys/remove'):
            self.assertIn(path, paths)


if __name__ == '__main__':
    unittest.main()
