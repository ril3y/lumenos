"""Real throwaway signatures and local private-CA HTTPS; no device or deployment."""
import base64
import hashlib
import http.server
import importlib.util
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'services/lumenos-update' / (name + '.py'))
    value = importlib.util.module_from_spec(spec); sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


P, T = module('developer_policy'), module('developer_transport')


def command(*args, data=None):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True).stdout


class SignatureAdapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.work.cleanup)
        cls.folder = Path(cls.work.name)
        for name in ['dev', 'stable', 'stranger']:
            command('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(cls.folder / name))
        cls.dev = ' '.join((cls.folder / 'dev.pub').read_text().split()[:2])
        cls.fp = P.public_key(cls.dev).fingerprint
        cls.raw = b'{"schema":1,"component":"ui","version":"0.6.4-dev.20261228.1"}\n'
        cls.sig = command('ssh-keygen', '-Y', 'sign', '-n', 'lumenos-update-dev',
                          '-f', str(cls.folder / 'dev'), data=cls.raw)
        cls.allowed = P.public_key(cls.dev).allowed_signers('ui')

    def test_real_signature_binds_exact_bytes_namespace_principal_and_key(self):
        verifier = T.Verifier()
        self.assertEqual(verifier.verify(self.raw, self.sig, self.allowed,
                                        'lumenos-development', 'lumenos-update-dev'), self.fp)
        stranger = ' '.join((self.folder / 'stranger.pub').read_text().split()[:2])
        variants = [(self.raw + b' ', self.sig, self.allowed, 'lumenos-development', 'lumenos-update-dev'),
                    (self.raw, self.sig, P.public_key(stranger).allowed_signers('ui'),
                     'lumenos-development', 'lumenos-update-dev'),
                    (self.raw, self.sig, P.public_key(self.dev).allowed_signers('os'),
                     'lumenos-development', 'lumenos-os-update-dev'),
                    (self.raw, b'garbage', self.allowed, 'lumenos-development', 'lumenos-update-dev'),
                    (self.raw, self.sig, self.allowed, 'lumenos-release', 'lumenos-update')]
        for args in variants:
            with self.subTest(role=args[-2:]), self.assertRaises(T.DeveloperError):
                verifier.verify(*args)

    def test_stable_signature_identifies_actual_key_in_a_multi_key_store(self):
        stable = ' '.join((self.folder / 'stable.pub').read_text().split()[:2])
        stranger = ' '.join((self.folder / 'stranger.pub').read_text().split()[:2])
        allowed = ''.join('lumenos-release namespaces="lumenos-update,lumenos-os-update" '
                          + key + '\n' for key in [stranger, stable]).encode()
        sig = command('ssh-keygen', '-Y', 'sign', '-n', 'lumenos-update',
                      '-f', str(self.folder / 'stable'), data=self.raw)
        self.assertEqual(T.Verifier().verify(self.raw, sig, allowed, 'lumenos-release', 'lumenos-update'),
                         P.public_key(stable).fingerprint)
        with self.assertRaises(T.DeveloperError):
            T.Verifier().verify(self.raw, sig, allowed, 'lumenos-development', 'lumenos-update-dev')

    def test_bounds_and_role_mismatches_refuse_before_spawn(self):
        with mock.patch.object(T.subprocess, 'run') as run:
            for raw, sig, signers in [(b'', self.sig, self.allowed),
                                      (b'x' * (T.MAX_STATEMENT + 1), self.sig, self.allowed),
                                      (self.raw, b'x' * (T.MAX_SIGNATURE + 1), self.allowed),
                                      (self.raw, self.sig, b'x' * (T.MAX_SIGNERS + 1))]:
                with self.assertRaises(T.DeveloperError):
                    T.Verifier().verify(raw, sig, signers, 'lumenos-development', 'lumenos-update-dev')
            with self.assertRaises(T.DeveloperError):
                T.Verifier().verify(self.raw, self.sig, self.allowed, 'lumenos-release', 'lumenos-update-dev')
            run.assert_not_called()

    def test_no_descriptor_leak_and_tool_failures_are_fixed_refusals(self):
        before = len(os.listdir('/proc/self/fd'))
        for _ in range(3):
            self.assertEqual(T.Verifier().verify(self.raw, self.sig, self.allowed,
                                                'lumenos-development', 'lumenos-update-dev'), self.fp)
        self.assertEqual(len(os.listdir('/proc/self/fd')), before)
        with self.assertRaisesRegex(T.DeveloperError, 'unavailable'):
            T.Verifier(tool='/no-such-verifier').verify(self.raw, self.sig, self.allowed,
                                                       'lumenos-development', 'lumenos-update-dev')
        with self.assertRaisesRegex(T.DeveloperError, 'does not verify'):
            T.Verifier(tool='/bin/false').verify(self.raw, self.sig, self.allowed,
                                                'lumenos-development', 'lumenos-update-dev')

    def test_child_ids_environment_and_only_explicit_public_fds(self):
        import fcntl
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp); folder.chmod(0o755)
            tool = folder / 'probe'
            tool.write_text('''#!/usr/bin/python3 -I
import hashlib,json,os,sys
body=sys.stdin.buffer.read()
fds=[]
for name in os.listdir('/proc/self/fd'):
 try: os.fstat(int(name)); fds.append(int(name))
 except OSError: pass
print(json.dumps({'uid':os.geteuid(),'gid':os.getegid(),'groups':os.getgroups(),
 'env':dict(os.environ),'fds':sorted(fds),'body':hashlib.sha256(body).hexdigest()}))
print('Good test signature SHA256:''' + self.fp.split(':', 1)[1] + "')\n")
            tool.chmod(0o755)
            secret = os.open(folder / 'not-for-child', os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            leak = fcntl.fcntl(secret, fcntl.F_DUPFD, 80); os.close(secret)
            os.set_inheritable(leak, True)
            captured = []
            actual_run = subprocess.run

            def observe(*args, **kwargs):
                result = actual_run(*args, **kwargs)
                captured.append((json.loads(result.stdout.splitlines()[0]), kwargs))
                return result

            try:
                with mock.patch.object(T.subprocess, 'run', side_effect=observe):
                    self.assertEqual(T.Verifier(tool=str(tool), tool_owner=os.geteuid()).verify(
                        self.raw, self.sig, self.allowed, 'lumenos-development', 'lumenos-update-dev'), self.fp)
            finally:
                os.close(leak)
            report, kwargs = captured[0]
            expected_ids = (65534, 65534, []) if os.geteuid() == 0 else (
                os.geteuid(), os.getegid(), os.getgroups())
            self.assertEqual((report['uid'], report['gid'], report['groups']), expected_ids)
            # Python may add LC_CTYPE to coerce its locale; no caller environment is inherited.
            self.assertTrue(set(report['env']) <= {'PATH', 'LC_ALL', 'LC_CTYPE'})
            self.assertEqual(report['fds'], sorted([0, 1, 2, *kwargs['pass_fds']]))
            self.assertNotIn(leak, report['fds'])
            self.assertEqual(report['body'], hashlib.sha256(self.raw).hexdigest())


class PrivateHttps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.work.cleanup)
        folder = Path(cls.work.name)
        command('openssl', 'req', '-x509', '-newkey', 'ed25519', '-nodes', '-days', '1',
                '-subj', '/CN=Private transport test CA', '-addext', 'basicConstraints=critical,CA:TRUE',
                '-keyout', str(folder / 'ca.key'), '-out', str(folder / 'ca.pem'))
        command('openssl', 'req', '-new', '-newkey', 'ed25519', '-nodes', '-subj', '/CN=localhost',
                '-keyout', str(folder / 'server.key'), '-out', str(folder / 'server.csr'))
        (folder / 'ext').write_text('basicConstraints=critical,CA:FALSE\nsubjectAltName=DNS:localhost\n')
        command('openssl', 'x509', '-req', '-in', str(folder / 'server.csr'), '-days', '1',
                '-CA', str(folder / 'ca.pem'), '-CAkey', str(folder / 'ca.key'), '-CAcreateserial',
                '-extfile', str(folder / 'ext'), '-out', str(folder / 'server.pem'))
        cls.pem = (folder / 'ca.pem').read_text()
        cls.ca = P.certificate_authority({'pem': cls.pem,
            'sha256': hashlib.sha256(ssl.PEM_cert_to_DER_cert(cls.pem)).hexdigest()})
        cls.requests = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                cls.requests.append(self.path)
                if self.path in ('/dev/slow-body','/dev/slow-headers'):
                    import time
                    try:
                        if self.path=='/dev/slow-headers':
                            for byte in b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n':
                                self.wfile.write(bytes([byte])); self.wfile.flush(); time.sleep(0.02)
                        else:
                            self.send_response(200);self.send_header('Content-Length','100');self.end_headers()
                            for _ in range(100):self.wfile.write(b'x');self.wfile.flush();time.sleep(0.02)
                    except (BrokenPipeError,ConnectionResetError,ssl.SSLError):pass
                    return
                if self.path in ('/dev/status-403','/dev/status-500'):
                    self.send_error(int(self.path.rsplit('-',1)[1]));return
                if self.path == '/dev/redirect':
                    self.send_response(302)
                    self.send_header('Location', cls.url + '/dev/data')
                    self.end_headers(); return
                if self.path != '/dev/data':
                    self.send_error(404); return
                self.send_response(200); self.send_header('Content-Length', '4'); self.end_headers()
                self.wfile.write(b'data')

            def log_message(self, *_): pass

        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(folder / 'server.pem', folder / 'server.key')
        cls.server.socket = context.wrap_socket(cls.server.socket, server_side=True)
        cls.url = 'https://localhost:' + str(cls.server.server_port)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True); cls.thread.start()
        cls.addClassCleanup(cls.stop)

    @classmethod
    def stop(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join(timeout=5)

    def transport(self, check=lambda: None):
        wire = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes([4]) * 32
        endpoint = P.Endpoint(self.url + '/dev/ui-dev.json',
                              P.public_key('ssh-ed25519 ' + base64.b64encode(wire).decode()), self.ca)
        return T.HttpsTransport(P, endpoint, check=check)

    def test_private_ca_fetch_is_bounded_has_progress_and_does_not_use_proxy(self):
        checks, progress = [], []
        context_factory = ssl._create_default_https_context
        with mock.patch.dict(os.environ, {'HTTPS_PROXY': 'http://127.0.0.1:1', 'NO_PROXY': ''}):
            raw = self.transport(lambda: checks.append(True)).fetch(self.url + '/dev/data', 4, progress.append)
        self.assertEqual(raw, b'data'); self.assertEqual(progress, [4]); self.assertEqual(len(checks), 2)
        self.assertIs(ssl._create_default_https_context, context_factory)

    def test_redirect_wrong_origin_path_scheme_and_oversize_refuse(self):
        self.requests.clear()
        with self.assertRaisesRegex(T.DeveloperError, 'redirect'):
            self.transport().fetch(self.url + '/dev/redirect', 64)
        self.assertEqual(self.requests, ['/dev/redirect'])
        for url in [self.url + '/outside', self.url.replace('localhost', '127.0.0.1') + '/dev/data',
                    self.url.replace('https:', 'http:') + '/dev/data', self.url + '/dev/%2e%2e/data']:
            with self.subTest(url=url), self.assertRaises(T.DeveloperError):
                self.transport().fetch(url, 64)
        with self.assertRaisesRegex(T.DeveloperError, 'bounds'):
            self.transport().fetch(self.url + '/dev/data', 3)
        with self.assertRaises(T.DeveloperError):
            self.transport().fetch(self.url + '/dev/not-found', 64)

    def test_overall_deadline_stops_trickled_headers_and_body_and_restores_alarm(self):
        import signal,time
        before=signal.getsignal(signal.SIGALRM)
        for path in ('slow-body','slow-headers'):
            transport=self.transport();transport.budget=0.15
            started=time.monotonic()
            with self.assertRaisesRegex(T.DeveloperError,'deadline'):
                transport.fetch(self.url+'/dev/'+path,100)
            self.assertLess(time.monotonic()-started,2)
            self.assertEqual(signal.getsignal(signal.SIGALRM),before)
            self.assertEqual(signal.getitimer(signal.ITIMER_REAL),(0.0,0.0))

    def test_hostname_verification_and_policy_recheck_fail_closed(self):
        endpoint = self.transport().endpoint
        wrong = P.Endpoint(endpoint.url.replace('localhost', '127.0.0.1'), endpoint.key, endpoint.ca)
        with self.assertRaisesRegex(T.DeveloperError, 'TLS verification'):
            T.HttpsTransport(P, wrong).fetch(wrong.url.replace('ui-dev.json', 'data'), 4)
        checks = []

        def changed():
            checks.append(True)
            if len(checks) == 2: raise ValueError('synthetic changed policy')

        with self.assertRaisesRegex(ValueError, 'changed policy'):
            self.transport(changed).fetch(self.url + '/dev/data', 4)


if __name__ == '__main__':
    unittest.main()
