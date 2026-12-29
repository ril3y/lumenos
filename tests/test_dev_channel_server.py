"""scripts/dev/serve-dev-channel.py: throwaway PKI, exact URL map, refusals, HTTPS client compatibility.

Everything runs against 127.0.0.1 with ephemeral ports and temp directories.
No system trust store is touched; clients trust only the throwaway CA.
"""
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('serve_dev_channel', ROOT / 'scripts/dev/serve-dev-channel.py')
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

HAVE_OPENSSL = shutil.which('openssl') is not None
V = '1.2.3-dev.20261228.1'
CHANNEL = b'{"channel":"dev","version":"' + V.encode() + b'"}\n'
SIG = b'-----BEGIN SSH SIGNATURE-----\nfake\n-----END SSH SIGNATURE-----\n'
MANIFEST = b'{"manifest":true}\n'
ARCHIVE = bytes(range(256)) * 1000


def make_pki(directory, hosts=('127.0.0.1', 'localhost')):
    return S.init_pki(str(directory), list(hosts), 30)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def build_files(root, version):
    base = root / 'ui/builds' / version
    write(base / f'lumenos-ui-{version}.manifest.json', MANIFEST)
    write(base / f'lumenos-ui-{version}.tar.gz', ARCHIVE)


def make_root(root):
    write(root / S.MARKER, b'{"schema":1}\n')
    write(root / 'ui/current', b'1\n')
    write(root / 'ui/revisions/1/channel.json', CHANNEL)
    write(root / 'ui/revisions/1/channel.json.sig', SIG)
    build_files(root, V)


def build_path(version, ext='tar.gz', name=None):
    return f'/ui/builds/{version}/lumenos-ui-{name or version}.{ext}'


class Response:
    def __init__(self, raw):
        head, _, self.body = raw.partition(b'\r\n\r\n')
        lines = head.decode('latin-1').split('\r\n')
        self.status = int(lines[0].split(' ')[1]) if lines[0].startswith('HTTP/') else None
        self.headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(':')
            self.headers[name.strip().lower()] = value.strip()


@unittest.skipUnless(HAVE_OPENSSL, 'openssl command not available')
class ServerFixture(unittest.TestCase):
    max_clients = S.MAX_CLIENTS

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.pki = cls.tmp / 'pki'
        cls.fingerprint = make_pki(cls.pki)
        cls.root = cls.tmp / 'served'
        make_root(cls.root)
        cls.log = io.StringIO()
        store = S.ServedRoot(str(cls.root))
        context = S.tls_context(str(cls.pki / 'server.pem'), str(cls.pki / 'server.key'))
        cls.server = S.ChannelServer(('127.0.0.1', 0), store, context, cls.log, cls.max_clients)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={'poll_interval': 0.05})
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()
        shutil.rmtree(cls.tmp)

    def client_context(self, trust=True):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if trust:
            context.load_verify_locations(cafile=str(self.pki / 'ca.pem'))
        return context

    def raw(self, data, hostname='localhost'):
        """Send raw bytes over a verified TLS connection; read the reply until close."""
        with socket.create_connection(('127.0.0.1', self.port), timeout=10) as plain:
            with self.client_context().wrap_socket(plain, server_hostname=hostname) as tls:
                tls.sendall(data)
                chunks = []
                while True:
                    try:
                        chunk = tls.recv(65536)
                    except (ssl.SSLEOFError, ConnectionResetError):
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
        return Response(b''.join(chunks))

    def request(self, path, method='GET', extra=b''):
        line = f'{method} {path} HTTP/1.1\r\nHost: localhost\r\n'.encode() + extra + b'\r\n'
        return self.raw(line)

    def assert_refused(self, path, statuses=(400, 404), method='GET'):
        response = self.request(path, method)
        self.assertIn(response.status, statuses, path)
        self.assertNotIn(b'<', response.body)
        if len(path) > 4:
            self.assertNotIn(path.encode(), response.body)
        self.assertLess(len(response.body), 64)
        return response

    def set_current(self, data):
        current = self.root / 'ui/current'
        saved = current.read_bytes()
        self.addCleanup(current.write_bytes, saved)
        current.unlink()
        if isinstance(data, bytes):
            current.write_bytes(data)


class Fetching(ServerFixture):
    def urlopen(self, path, method='GET', context=None, host='localhost'):
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=context or self.client_context()))
        request = urllib.request.Request(f'https://{host}:{self.port}{path}', method=method,
                                         headers={'User-Agent': 'lumenos-update-dev/1'})
        return opener.open(request, timeout=10)

    def test_published_files_match_exactly(self):
        cases = {'/ui/channel.json': (CHANNEL, 'application/json'),
                 '/ui/channel.json.sig': (SIG, 'text/plain'),
                 build_path(V, 'manifest.json'): (MANIFEST, 'application/json'),
                 build_path(V): (ARCHIVE, 'application/gzip')}
        for path, (expected, content_type) in cases.items():
            with self.subTest(path=path), self.urlopen(path) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), expected)
                self.assertEqual(response.headers['Content-Type'], content_type)
                self.assertEqual(response.headers['Content-Length'], str(len(expected)))
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
                self.assertEqual(response.headers['Server'], 'lumenos-dev-channel')
                self.assertIsNone(response.headers['Transfer-Encoding'])
                self.assertIsNone(response.headers['Location'])

    def test_ip_san_verifies(self):
        with self.urlopen('/ui/channel.json', host='127.0.0.1') as response:
            self.assertEqual(response.read(), CHANNEL)

    def test_head_returns_headers_only(self):
        with self.urlopen(build_path(V), method='HEAD') as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers['Content-Length'], str(len(ARCHIVE)))
            self.assertEqual(response.read(), b'')

    def test_client_without_ca_fails_verification(self):
        with self.assertRaises(urllib.error.URLError) as caught:
            self.urlopen('/ui/channel.json', context=self.client_context(trust=False))
        self.assertIsInstance(caught.exception.reason, ssl.SSLCertVerificationError)

    def test_name_outside_san_fails(self):
        with socket.create_connection(('127.0.0.1', self.port), timeout=10) as plain:
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.client_context().wrap_socket(plain, server_hostname='not-in-san.example')

    def test_tls_is_at_least_1_2(self):
        with socket.create_connection(('127.0.0.1', self.port), timeout=10) as plain:
            with self.client_context().wrap_socket(plain, server_hostname='localhost') as tls:
                self.assertIn(tls.version(), ('TLSv1.2', 'TLSv1.3'))
                tls.sendall(b'GET /ui/channel.json HTTP/1.1\r\nHost: localhost\r\n\r\n')

    def test_log_line_per_request_without_key_material(self):
        self.request('/ui/channel.json')
        lines = [line for line in self.log.getvalue().splitlines() if 'GET /ui/channel.json 200' in line]
        self.assertTrue(lines)
        self.assertRegex(lines[-1], r'^127\.0\.0\.1 GET /ui/channel\.json 200 \d+$')
        self.assertNotIn('PRIVATE KEY', self.log.getvalue())


class Refusals(ServerFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        builds = cls.root / 'ui/builds'
        other = '1.2.3-dev.20261228.2'
        build_files(cls.root, other)
        build_files(cls.root, '1.0.0-dev.20260230.1')  # 30 February
        sym_file = '1.2.3-dev.20261228.3'
        (builds / sym_file).mkdir()
        (builds / sym_file / f'lumenos-ui-{sym_file}.tar.gz').symlink_to(
            builds / V / f'lumenos-ui-{V}.tar.gz')
        sym_dir = '1.2.3-dev.20261228.4'
        build_files(cls.tmp / 'elsewhere', sym_dir)
        (builds / sym_dir).symlink_to(cls.tmp / 'elsewhere/ui/builds' / sym_dir)
        dir_as_file = '1.2.3-dev.20261228.5'
        (builds / dir_as_file / f'lumenos-ui-{dir_as_file}.tar.gz').mkdir(parents=True)
        big = '1.2.3-dev.20261228.6'
        build_files(cls.root, big)
        os.truncate(builds / big / f'lumenos-ui-{big}.tar.gz', S.ARCHIVE_BUDGET + 1)
        os.truncate(builds / big / f'lumenos-ui-{big}.manifest.json', S.MANIFEST_BUDGET + 1)
        cls.versions = {'other': other, 'sym_file': sym_file, 'sym_dir': sym_dir,
                        'dir_as_file': dir_as_file, 'big': big}

    def test_traversal_and_escapes(self):
        for path in ('/ui/../x', '/ui/builds/..%2f', '/ui/./channel.json', '/ui/%2e%2e/current',
                     '/ui\\channel.json', '//ui/channel.json', '/ui//channel.json',
                     f'/ui/builds/{V}/../../revisions/1/channel.json'):
            with self.subTest(path=path):
                self.assert_refused(path, (400,))

    def test_query_and_fragment(self):
        for path in ('/ui/channel.json?x=1', '/ui/channel.json?', '/ui/channel.json#top',
                     build_path(V) + '?download'):
            with self.subTest(path=path):
                self.assert_refused(path, (400,))

    def test_only_the_url_map_is_served(self):
        for path in ('/', '/ui/', '/ui', '/' + S.MARKER, '/ui/.hidden', '/ui/current',
                     '/ui/revisions/1/channel.json', '/ui/revisions/1/channel.json.sig',
                     '/ui/builds/', f'/ui/builds/{V}', f'/ui/builds/{V}/',
                     f'/ui/builds/{V}/lumenos-ui-{V}.tar', f'/ui/builds/{V}/other.tar.gz',
                     '/index.html', '/ui/channel.json/', '/ui/channel.json.sig.bak'):
            with self.subTest(path=path):
                self.assert_refused(path, (404,))

    def test_absolute_form_and_asterisk(self):
        for target in (f'https://localhost:{self.port}/ui/channel.json', '*', 'localhost:443'):
            with self.subTest(target=target):
                self.assert_refused(target, (400,))

    def test_version_rules(self):
        bad = [build_path(V, name=self.versions['other']),          # directory and name differ
               build_path('1.0.0-dev.20260230.1'),                  # not a calendar date
               build_path('01.2.3-dev.20261228.1'), build_path('1.2.3-dev.20261228.0'),
               build_path('1.2.3-dev.2026122.1'), build_path('1.2.3.20261228.1'),
               build_path('1.2.3-rc.20261228.1')]
        for path in bad:
            with self.subTest(path=path):
                self.assert_refused(path, (404,))
        self.assertEqual(self.request(build_path(self.versions['other'])).status, 200)

    def test_symlinks_and_directories_are_not_served(self):
        for key in ('sym_file', 'sym_dir', 'dir_as_file'):
            with self.subTest(case=key):
                self.assert_refused(build_path(self.versions[key]), (404,))

    def test_over_budget_build_files(self):
        big = self.versions['big']
        for ext in ('tar.gz', 'manifest.json'):
            with self.subTest(ext=ext):
                response = self.assert_refused(build_path(big, ext), (404, 500))
                self.assertLess(len(response.body), 64)

    def test_methods(self):
        for method in ('POST', 'PUT', 'DELETE', 'OPTIONS', 'TRACE', 'PATCH', 'CONNECT'):
            with self.subTest(method=method):
                response = self.assert_refused('/ui/channel.json', (405,), method)
                self.assertEqual(response.headers['allow'], 'GET, HEAD')

    def test_request_bodies(self):
        cases = [b'Content-Length: 5\r\n\r\nhello',
                 b'Transfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n',
                 b'Expect: 100-continue\r\nContent-Length: 0\r\n',
                 b'Content-Length: 0\r\nContent-Length: 0\r\n']
        for extra in cases:
            with self.subTest(extra=extra):
                head, _, body = extra.partition(b'\r\n\r\n')
                data = b'GET /ui/channel.json HTTP/1.1\r\nHost: localhost\r\n' + head
                data += (b'\r\n' if head.endswith(b'\r\n') else b'\r\n\r\n') + body
                self.assertEqual(self.raw(data).status, 400)
        put = b'PUT /ui/channel.json HTTP/1.1\r\nHost: localhost\r\nContent-Length: 2\r\n\r\nxx'
        self.assertEqual(self.raw(put).status, 400)
        ok = self.request('/ui/channel.json', extra=b'Content-Length: 0\r\n')
        self.assertEqual(ok.status, 200)

    def test_size_limits_and_malformed_requests(self):
        self.assert_refused('/ui/' + 'a' * 600, (400,))
        many = b''.join(b'X-H%d: v\r\n' % i for i in range(40))
        self.assertEqual(self.request('/ui/channel.json', extra=many).status, 431)
        self.assertEqual(self.request('/ui/channel.json', extra=b'X-Big: ' + b'a' * 2000 + b'\r\n').status, 431)
        self.assertEqual(self.raw(b'GET /ui/channel.json HTTP/1.1\r\nX: ' + b'a' * 9000).status, 431)
        for data in (b'GET /ui/channel.json HTTP/2.0\r\n\r\n', b'GET /ui/channel.json\r\n\r\n',
                     b'GET  /ui/channel.json HTTP/1.1\r\n\r\n', b'\x00\xff\r\n\r\n',
                     b'GET /ui/channel.json HTTP/1.1\r\n folded\r\n\r\n',
                     'GET /ui/chännel.json HTTP/1.1\r\n\r\n'.encode()):
            with self.subTest(data=data):
                self.assertIn(self.raw(data).status, (400, 505))


class ChannelPointer(ServerFixture):
    def assert_unavailable(self):
        for path in ('/ui/channel.json', '/ui/channel.json.sig'):
            with self.subTest(path=path):
                self.assertEqual(self.assert_refused(path, (503,)).status, 503)

    def test_valid_pointer_serves(self):
        self.assertEqual(self.request('/ui/channel.json').body, CHANNEL)

    def test_missing_current(self):
        self.set_current(None)
        self.assert_unavailable()

    def test_garbage_current(self):
        for data in (b'', b'1', b'01\n', b'0\n', b'+1\n', b' 1\n', b'1\n\n', b'1\r\n', b'abc\n',
                     b'9007199254740992\n', b'99999999999999999\n', b'1.0\n'):
            with self.subTest(data=data):
                self.set_current(data)
                self.assert_unavailable()

    def test_current_naming_a_missing_revision(self):
        self.set_current(b'7\n')
        self.assert_unavailable()

    def test_largest_revision_is_accepted(self):
        revision = self.root / 'ui/revisions/9007199254740991'
        write(revision / 'channel.json', b'{"max":true}\n')
        self.addCleanup(shutil.rmtree, revision)
        self.set_current(b'9007199254740991\n')
        self.assertEqual(self.request('/ui/channel.json').body, b'{"max":true}\n')

    def test_symlinked_current_or_revision(self):
        current = self.root / 'ui/current'
        self.set_current(None)
        (self.tmp / 'current-elsewhere').write_bytes(b'1\n')
        current.symlink_to(self.tmp / 'current-elsewhere')
        self.assert_unavailable()
        current.unlink()
        current.write_bytes(b'2\n')
        (self.root / 'ui/revisions/2').symlink_to(self.root / 'ui/revisions/1')
        self.addCleanup((self.root / 'ui/revisions/2').unlink)
        self.assert_unavailable()

    def test_over_budget_channel(self):
        revision = self.root / 'ui/revisions/3'
        write(revision / 'channel.json', b' ' * (S.CHANNEL_BUDGET + 1))
        write(revision / 'channel.json.sig', b' ' * (S.SIG_BUDGET + 1))
        self.addCleanup(shutil.rmtree, revision)
        self.set_current(b'3\n')
        self.assert_unavailable()


class BoundedClients(ServerFixture):
    max_clients = 1

    def test_extra_connection_is_closed(self):
        with socket.create_connection(('127.0.0.1', self.port), timeout=10) as holder:
            holder.sendall(b'')  # holds the only slot without a handshake
            for _ in range(50):
                with socket.create_connection(('127.0.0.1', self.port), timeout=10) as extra:
                    if extra.recv(1) == b'':
                        break
            else:
                self.fail('extra connection was not closed')
        for _ in range(100):  # the slot frees once the holder disconnects
            try:
                if self.request('/ui/channel.json').status == 200:
                    break
            except (ssl.SSLError, ConnectionError):
                time.sleep(0.05)
        else:
            self.fail('slot was not released')


@unittest.skipUnless(HAVE_OPENSSL, 'openssl command not available')
class InitPki(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_modes_and_files(self):
        pki = self.tmp / 'pki'
        make_pki(pki)
        self.assertEqual(os.stat(pki).st_mode & 0o777, 0o700)
        self.assertEqual(sorted(os.listdir(pki)), sorted(S.PKI_FILES))
        for name in ('ca.key', 'server.key'):
            self.assertEqual(os.stat(pki / name).st_mode & 0o777, 0o600, name)
            self.assertIn(b'PRIVATE KEY', (pki / name).read_bytes())

    def test_refuses_to_overwrite(self):
        pki = self.tmp / 'pki'
        make_pki(pki)
        before = {name: (pki / name).read_bytes() for name in S.PKI_FILES}
        with self.assertRaises(S.UsageError):
            make_pki(pki)
        self.assertEqual(before, {name: (pki / name).read_bytes() for name in S.PKI_FILES})
        partial = self.tmp / 'partial'
        partial.mkdir(mode=0o700)
        (partial / 'server.key').write_bytes(b'owner key')
        with self.assertRaises(S.UsageError):
            make_pki(partial)
        self.assertEqual(os.listdir(partial), ['server.key'])
        self.assertEqual((partial / 'server.key').read_bytes(), b'owner key')

    def test_refuses_dir_inside_served_root(self):
        root = self.tmp / 'served'
        make_root(root)
        for target in (root, root / 'pki', root / 'ui' / 'deep' / 'pki'):
            with self.subTest(target=target), self.assertRaises(S.UsageError):
                make_pki(target)
        self.assertFalse((root / 'pki').exists())

    def test_fingerprint_is_sha256_of_der(self):
        pki = self.tmp / 'pki'
        fingerprint = make_pki(pki)
        der = ssl.PEM_cert_to_DER_cert((pki / 'ca.pem').read_text())
        self.assertEqual(fingerprint, hashlib.sha256(der).hexdigest())
        self.assertRegex(fingerprint, r'^[0-9a-f]{64}$')
        openssl = subprocess.run(['openssl', 'x509', '-in', str(pki / 'ca.pem'), '-noout',
                                  '-fingerprint', '-sha256'], capture_output=True, text=True, check=True)
        self.assertEqual(openssl.stdout.strip().split('=', 1)[1].replace(':', '').lower(), fingerprint)
        out = io.StringIO()
        self.assertEqual(S.main(['fingerprint', '--ca', str(pki / 'ca.pem')], out), 0)
        self.assertIn(f'    {fingerprint}\n', out.getvalue())
        self.assertIn((pki / 'ca.pem').read_text(), out.getvalue())

    def test_cli_prints_fingerprint_paths_and_url(self):
        pki = self.tmp / 'pki'
        out = io.StringIO()
        self.assertEqual(S.main(['init-pki', '--dir', str(pki), '--host', '192.0.2.7',
                                 '--host', 'mirror-dev.lan', '--days', '5'], out), 0)
        text = out.getvalue()
        fingerprint = S.ca_fingerprint((pki / 'ca.pem').read_text())
        self.assertIn(f'\n    {fingerprint}\n', text)
        self.assertIn(str(pki.resolve() / 'ca.pem'), text)
        self.assertIn('https://192.0.2.7:8443/ui/channel.json', text)
        self.assertIn('https://mirror-dev.lan:8443/ui/channel.json', text)
        self.assertNotIn('PRIVATE KEY', text)

    def test_san_covers_ip_and_dns_hosts(self):
        pki = self.tmp / 'pki'
        make_pki(pki, ('192.0.2.7', 'Mirror-Dev.lan', '::1'))
        result = subprocess.run(['openssl', 'x509', '-in', str(pki / 'server.pem'), '-noout',
                                 '-ext', 'subjectAltName'], capture_output=True, text=True, check=True)
        names = sorted(n.strip() for n in result.stdout.splitlines()[1].split(','))
        self.assertEqual(names, ['DNS:mirror-dev.lan', 'IP Address:0:0:0:0:0:0:0:1', 'IP Address:192.0.2.7'])
        verify = subprocess.run(['openssl', 'verify', '-CAfile', str(pki / 'ca.pem'),
                                 str(pki / 'server.pem')], capture_output=True, text=True)
        self.assertEqual(verify.returncode, 0, verify.stderr)

    def test_bad_hosts(self):
        for hosts in ([], ['*.lan'], ['bad_name'], ['a..b'], ['x' * 64 + '.lan'], ['dup', 'DUP']):
            with self.subTest(hosts=hosts), self.assertRaises(S.UsageError):
                S.init_pki(str(self.tmp / 'pki'), hosts, 5)


@unittest.skipUnless(HAVE_OPENSSL, 'openssl command not available')
class ServeRefusals(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.pki = cls.tmp / 'pki'
        make_pki(cls.pki)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=self.tmp))
        make_root(self.root)

    def build(self, root=None, cert=None, key=None):
        server = S.build_server(str(root or self.root), str(cert or self.pki / 'server.pem'),
                                str(key or self.pki / 'server.key'), '127.0.0.1', 0, io.StringIO())
        server.server_close()

    def test_accepts_valid_inputs(self):
        self.build()

    def test_root_without_marker(self):
        (self.root / S.MARKER).unlink()
        with self.assertRaises(S.UsageError):
            self.build()
        (self.root / S.MARKER).write_bytes(b'{"schema":2}')
        with self.assertRaises(S.UsageError):
            self.build()
        (self.root / S.MARKER).unlink()
        (self.root / S.MARKER).symlink_to(self.tmp / 'nowhere')
        with self.assertRaises(S.UsageError):
            self.build()

    def test_cert_or_key_inside_root(self):
        for name in ('server.pem', 'server.key'):
            inside = self.root / 'ui' / name
            shutil.copy(self.pki / name, inside)
            os.chmod(inside, 0o600)
            with self.subTest(name=name), self.assertRaises(S.UsageError):
                self.build(**{'cert' if name.endswith('pem') else 'key': inside})
        link = self.tmp / 'linked.key'
        link.symlink_to(self.root / 'ui/server.key')
        with self.assertRaises(S.UsageError):
            self.build(key=link)

    def test_group_readable_key(self):
        loose = self.tmp / 'loose.key'
        shutil.copy(self.pki / 'server.key', loose)
        os.chmod(loose, 0o640)
        with self.assertRaises(S.UsageError):
            self.build(key=loose)

    def test_refuses_root_user(self):
        with mock.patch.object(S.os, 'geteuid', return_value=0), self.assertRaises(S.UsageError):
            self.build()

    def test_cli_reports_refusal(self):
        with mock.patch.object(S.os, 'geteuid', return_value=0), \
                mock.patch.object(S.sys, 'stderr', io.StringIO()) as err:
            code = S.main(['serve', '--root', str(self.root), '--cert', str(self.pki / 'server.pem'),
                           '--key', str(self.pki / 'server.key'), '--bind', '127.0.0.1', '--port', '0'])
        self.assertEqual(code, 2)
        self.assertIn('root', err.getvalue())


if __name__ == '__main__':
    unittest.main()
