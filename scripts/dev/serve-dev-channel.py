#!/usr/bin/env python3
"""Host-only HTTPS server for the LumenOS developer update channel.

Subcommands: ``init-pki`` (throwaway private CA and server certificate),
``fingerprint`` (print a CA's SHA-256 fingerprint again) and ``serve``.

Security model
--------------
* Nothing here runs on the Mirror and nothing here makes metadata authentic.
  The Mirror verifies the SSHSIG over channel.json, the revision, and the
  manifest/archive digests. TLS with a pinned private CA only keeps the
  transport honest and lets the Mirror refuse a stranger's server.
* The server is unprivileged (refuses euid 0) and speaks HTTPS only, TLS 1.2+.
  There is no HTTP option, no redirect, no upload, no CGI, no listing.
* Private material never lives under the served root: ``init-pki`` refuses a
  directory inside a served root, and ``serve`` refuses a certificate or key
  inside it. PKI is never installed into any system trust store.
* No URL-to-filesystem mapping. Exactly four URL shapes are recognised (see
  docs/developer-channel-layout.md); every other path is refused before the
  filesystem is touched. Request targets are restricted to ``[A-Za-z0-9._/-]``,
  so query strings, fragments, percent-escapes and backslashes never reach the
  router, and ``.``/``..``/hidden segments are refused outright.
* Files are opened relative to a held root directory descriptor one component
  at a time with ``O_NOFOLLOW`` (directories with ``O_DIRECTORY`` too), so a
  symlink at any depth is refused. Only regular files within a per-kind size
  budget are served, and the bytes come from that held descriptor, so a rename
  after open cannot change what is sent.
* Resource bounds: at most ``MAX_CLIENTS`` concurrent connections (extra ones
  are closed), a per-socket timeout, a whole-request-head deadline, tight
  request line/header limits, no request bodies, one request per connection.
* One log line per request on stderr: client, method, path, status, bytes.
  Logged request text is reduced to printable ASCII; keys are never logged.
"""
import argparse
import datetime
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import socketserver
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
from email.utils import formatdate

MARKER = '.lumenos-dev-channel'
DEFAULT_PORT = 8443
MAX_CLIENTS = 8
SOCKET_TIMEOUT = 20.0
HEAD_DEADLINE = 20.0
MAX_REQUEST_LINE = 512
MAX_HEADER_LINE = 1024
MAX_HEADERS = 32
MAX_HEAD_BYTES = 8192
MAX_REVISION = 9007199254740991
CHUNK = 256 * 1024
SERVER_NAME = 'lumenos-dev-channel'

KiB, MiB = 1024, 1024 * 1024
CHANNEL_BUDGET = 64 * KiB
SIG_BUDGET = 8 * KiB
MANIFEST_BUDGET = 1 * MiB
ARCHIVE_BUDGET = 64 * MiB

PKI_FILES = ('ca.key', 'ca.pem', 'server.key', 'server.pem')

VERSION_RE = re.compile(
    r'^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)-dev\.([0-9]{8})\.([1-9][0-9]*)$')
BUILD_PATH_RE = re.compile(
    r'/ui/builds/(?P<dir>[^/]{1,64})/lumenos-ui-(?P<name>[^/]{1,64}?)'
    r'\.(?P<ext>manifest\.json|tar\.gz)')
TARGET_CHARS_RE = re.compile(r'[A-Za-z0-9._/-]+')
TOKEN_RE = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
REVISION_RE = re.compile(rb'[1-9][0-9]{0,15}\n')
DNS_LABEL_RE = re.compile(r'[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?')

REASONS = {200: 'OK', 400: 'Bad Request', 404: 'Not Found', 405: 'Method Not Allowed',
           431: 'Request Header Fields Too Large', 500: 'Internal Server Error',
           503: 'Service Unavailable', 505: 'HTTP Version Not Supported'}


class UsageError(Exception):
    """A refusal reported to the operator; the message is safe to print."""


class HttpError(Exception):
    def __init__(self, status):
        super().__init__(status)
        self.status = status


class NotServable(Exception):
    """The requested file is missing, not regular, behind a symlink or unreadable."""


class OverBudget(NotServable):
    """The file exists but is larger than its kind may ever be."""


# ---------------------------------------------------------------- utilities

def is_within(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return os.path.commonpath([path, root]) == root


def served_root_containing(path):
    """Return the nearest directory at or above ``path`` carrying the marker."""
    current = os.path.realpath(path)
    while True:
        if os.path.lexists(os.path.join(current, MARKER)):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def ca_fingerprint(pem_text):
    """Lower-case hex SHA-256 of the DER of the single certificate in ``pem_text``."""
    if pem_text.count('-----BEGIN CERTIFICATE-----') != 1:
        raise UsageError('CA file must contain exactly one PEM certificate')
    start = pem_text.index('-----BEGIN CERTIFICATE-----')
    end = pem_text.find('-----END CERTIFICATE-----', start)
    if end < 0:
        raise UsageError('CA file has no complete PEM certificate')
    block = pem_text[start:end + len('-----END CERTIFICATE-----')] + '\n'
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(block)).hexdigest()


def channel_url(host, port=DEFAULT_PORT):
    shown = f'[{host}]' if ':' in host else host
    suffix = '' if port == 443 else f':{port}'
    return f'https://{shown}{suffix}/ui/channel.json'


def printable(text, limit=200):
    return ''.join(c if '!' <= c <= '~' else '?' for c in text[:limit]) or '-'


# ---------------------------------------------------------------- init-pki

def classify_host(name):
    """Return ('IP', literal) or ('DNS', lower-case name); refuse anything else."""
    try:
        return 'IP', str(ipaddress.ip_address(name))
    except ValueError:
        pass
    host = name.lower()
    labels = host.split('.')
    if len(host) > 253 or not all(DNS_LABEL_RE.fullmatch(label) for label in labels):
        raise UsageError(f'not an IP address or DNS name: {printable(name)}')
    return 'DNS', host


def openssl_config(common_name, sans):
    alt = '\n'.join(f'{kind}.{i} = {value}' for i, (kind, value) in enumerate(sans, 1))
    return f"""[ req ]
distinguished_name = dn
prompt = no
[ dn ]
CN = {common_name}
[ ca_ext ]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
[ server_ext ]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always
subjectAltName = @alt
[ alt ]
{alt}
"""


def run_openssl(args, cwd):
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'OPENSSL_CONF': os.devnull}
    result = subprocess.run(['openssl', *args], cwd=cwd, env=env, capture_output=True)
    if result.returncode != 0:
        raise UsageError('openssl failed: ' + result.stderr.decode(errors='replace').strip()[:400])
    return result.stdout


def write_new(path, data, mode):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
    try:
        os.fchmod(fd, mode)
        os.write(fd, data)
    finally:
        os.close(fd)


def prepare_private_dir(path):
    if served_root_containing(path):
        raise UsageError('private directory is inside a served root; keep PKI outside it')
    if os.path.islink(path):
        raise UsageError('private directory must not be a symlink')
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        os.mkdir(path, 0o700)
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise UsageError('private directory must be a directory owned by the current user')
    if served_root_containing(path):
        raise UsageError('private directory is inside a served root; keep PKI outside it')
    existing = [name for name in PKI_FILES if os.path.lexists(os.path.join(path, name))]
    if existing:
        raise UsageError('private directory already holds PKI files; refusing to overwrite: '
                         + ', '.join(existing))
    os.chmod(path, 0o700)


def subject_alt_names(hosts):
    if not hosts:
        raise UsageError('at least one --host is required')
    sans = [classify_host(h) for h in hosts]
    if len({value for _, value in sans}) != len(sans):
        raise UsageError('duplicate --host')
    return sans


def generate_pki(stage, sans, days):
    """Create ca.key/ca.pem/server.key/server.pem inside the 0700 ``stage`` directory."""
    keygen = ['genpkey', '-algorithm', 'EC', '-pkeyopt', 'ec_paramgen_curve:P-256']
    write_new(os.path.join(stage, 'ca.key'), run_openssl(keygen, stage), 0o600)
    write_new(os.path.join(stage, 'server.key'), run_openssl(keygen, stage), 0o600)
    write_new(os.path.join(stage, 'ca.cnf'),
              openssl_config('LumenOS developer channel CA', sans).encode(), 0o600)
    write_new(os.path.join(stage, 'server.cnf'), openssl_config(sans[0][1], sans).encode(), 0o600)
    common = ['req', '-x509', '-new', '-sha256', '-days', str(days)]
    ca_pem = run_openssl(common + ['-config', 'ca.cnf', '-extensions', 'ca_ext', '-key', 'ca.key'], stage)
    write_new(os.path.join(stage, 'ca.pem'), ca_pem, 0o644)
    server_pem = run_openssl(common + ['-config', 'server.cnf', '-extensions', 'server_ext',
                                       '-key', 'server.key', '-CA', 'ca.pem', '-CAkey', 'ca.key'], stage)
    write_new(os.path.join(stage, 'server.pem'), server_pem, 0o644)


def init_pki(private_dir, hosts, days):
    """Create fresh PKI in ``private_dir``; return the CA fingerprint. Never overwrites."""
    sans = subject_alt_names(hosts)
    if not 1 <= days <= 3650:
        raise UsageError('--days must be between 1 and 3650')
    if shutil.which('openssl') is None:
        raise UsageError('the openssl command is required')
    prepare_private_dir(private_dir)
    stage = tempfile.mkdtemp(prefix='.pki-', dir=private_dir)
    try:
        generate_pki(stage, sans, days)
        for name in PKI_FILES:  # link() refuses an existing name: no overwrite race
            os.link(os.path.join(stage, name), os.path.join(private_dir, name))
    finally:
        shutil.rmtree(stage)
    with open(os.path.join(private_dir, 'ca.pem')) as handle:
        return ca_fingerprint(handle.read())


def print_fingerprint_block(fingerprint, out):
    out.write('\nCA certificate SHA-256 fingerprint (compare in the Mirror owner settings):\n\n'
              f'    {fingerprint}\n\n')


def cmd_init_pki(args, out):
    fingerprint = init_pki(args.dir, args.host, args.days)
    private = os.path.realpath(args.dir)
    print_fingerprint_block(fingerprint, out)
    out.write(f'CA certificate (give this PEM to the Mirror): {os.path.join(private, "ca.pem")}\n'
              f'Server certificate: {os.path.join(private, "server.pem")}\n'
              f'Server key:         {os.path.join(private, "server.key")}\n'
              f'CA key (keep offline-safe, never served): {os.path.join(private, "ca.key")}\n\n'
              'Channel URL to enter on the Mirror:\n')
    for host in args.host:
        out.write(f'    {channel_url(classify_host(host)[1])}\n')
    return 0


def cmd_fingerprint(args, out):
    with open(args.ca) as handle:
        pem = handle.read()
    print_fingerprint_block(ca_fingerprint(pem), out)
    out.write(pem if pem.endswith('\n') else pem + '\n')
    return 0


# ---------------------------------------------------------------- served root

class ServedRoot:
    """Read-only, no-follow access to files under one held root descriptor."""

    def __init__(self, path):
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)

    def close(self):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def open_file(self, parts, budget):
        """Return (fd, size) of a regular file at ``parts`` with no symlink anywhere."""
        current = self.fd
        try:
            for name in parts[:-1]:
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                dir_fd=current)
                if current != self.fd:
                    os.close(current)
                current = child
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                         dir_fd=current)
        except OSError as exc:
            raise NotServable(parts[-1]) from exc
        finally:
            if current != self.fd:
                os.close(current)
        return self._check_regular(fd, budget)

    @staticmethod
    def _check_regular(fd, budget):
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            os.close(fd)
            raise NotServable('not a regular file')
        if info.st_size > budget:
            os.close(fd)
            raise OverBudget('over budget')
        return fd, info.st_size

    def read_small(self, parts, budget):
        fd, size = self.open_file(parts, budget)
        try:
            data = read_exact(fd, size)
        finally:
            os.close(fd)
        if data is None:
            raise NotServable('file changed size while being read')
        return data

    def current_revision(self):
        """The revision named by ui/current, or None if it is missing or not canonical."""
        try:
            raw = self.read_small(('ui', 'current'), 32)
        except NotServable:
            return None
        if not REVISION_RE.fullmatch(raw):
            return None
        value = int(raw)
        return value if value <= MAX_REVISION else None


def read_exact(fd, size):
    chunks, remaining = [], size
    while remaining:
        chunk = os.read(fd, min(CHUNK, remaining))
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b''.join(chunks)


def check_marker(root):
    path = os.path.join(root, MARKER)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise UsageError(f'served root has no {MARKER} marker') from None
    if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
        raise UsageError(f'{MARKER} must be a small regular file')
    with open(path, 'rb') as handle:
        try:
            marker = json.loads(handle.read())
        except ValueError:
            marker = None
    if not isinstance(marker, dict) or marker.get('schema') != 1:
        raise UsageError(f'{MARKER} must be {{"schema":1}}')


# ---------------------------------------------------------------- routing

class Route:
    def __init__(self, parts, budget, content_type, channel=False):
        self.parts, self.budget, self.content_type, self.channel = parts, budget, content_type, channel


CHANNEL_ROUTES = {
    '/ui/channel.json': Route(('channel.json',), CHANNEL_BUDGET, 'application/json', True),
    '/ui/channel.json.sig': Route(('channel.json.sig',), SIG_BUDGET, 'text/plain', True),
}
BUILD_KINDS = {
    'manifest.json': (MANIFEST_BUDGET, 'application/json'),
    'tar.gz': (ARCHIVE_BUDGET, 'application/gzip'),
}


def valid_version(text):
    match = VERSION_RE.fullmatch(text)
    if not match:
        return False
    date = match.group(4)
    try:
        datetime.date(int(date[:4]), int(date[4:6]), int(date[6:]))
    except ValueError:
        return False
    return True


def validate_target(target):
    """Refuse every request target that is not a plain, normal origin-form path."""
    if not target.startswith('/') or not TARGET_CHARS_RE.fullmatch(target):
        raise HttpError(400)  # absolute-form, '*', query, fragment, '%', '\\', controls
    if '//' in target:
        raise HttpError(400)
    for segment in target[1:].split('/'):
        if segment in ('.', '..'):
            raise HttpError(400)
        if segment.startswith('.') or segment == '':
            raise HttpError(404)
    return target


def route(path):
    if path in CHANNEL_ROUTES:
        return CHANNEL_ROUTES[path]
    match = BUILD_PATH_RE.fullmatch(path)
    if not match or match['dir'] != match['name'] or not valid_version(match['dir']):
        raise HttpError(404)
    budget, content_type = BUILD_KINDS[match['ext']]
    version = match['dir']
    return Route(('ui', 'builds', version, f'lumenos-ui-{version}.{match["ext"]}'),
                 budget, content_type)


# ---------------------------------------------------------------- HTTP

class Request:
    def __init__(self, method, target, headers):
        self.method, self.target, self.headers = method, target, headers


def read_head(sock, deadline):
    """Read up to the blank line, bounded in bytes and in total time."""
    data = bytearray()
    while b'\r\n\r\n' not in data:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('request head deadline')
        sock.settimeout(min(remaining, SOCKET_TIMEOUT))
        chunk = sock.recv(MAX_HEAD_BYTES + 4 - len(data))
        if not chunk:
            raise ConnectionError('client closed before a full request')
        data += chunk
        if len(data) > MAX_HEAD_BYTES and b'\r\n\r\n' not in data:
            raise HttpError(431)
    sock.settimeout(SOCKET_TIMEOUT)
    head, _, rest = bytes(data).partition(b'\r\n\r\n')
    return head, rest


def parse_request_line(line):
    if len(line) > MAX_REQUEST_LINE:
        raise HttpError(400)
    parts = line.split(' ')
    if len(parts) != 3 or not TOKEN_RE.fullmatch(parts[0]):
        raise HttpError(400)
    method, target, version = parts
    if version not in ('HTTP/1.1', 'HTTP/1.0'):
        raise HttpError(505 if version.startswith('HTTP/') else 400)
    return method, target


def parse_headers(lines):
    if len(lines) > MAX_HEADERS:
        raise HttpError(431)
    headers = {}
    for line in lines:
        if len(line) > MAX_HEADER_LINE:
            raise HttpError(431)
        name, sep, value = line.partition(':')
        if not sep or not TOKEN_RE.fullmatch(name):
            raise HttpError(400)  # also refuses obs-fold continuation lines
        headers.setdefault(name.lower(), []).append(value.strip(' \t'))
    return headers


def refuse_body(headers, rest):
    if 'transfer-encoding' in headers or 'expect' in headers or rest:
        raise HttpError(400)
    lengths = headers.get('content-length', [])
    if len(lengths) > 1 or (lengths and lengths[0] != '0'):
        raise HttpError(400)


def parse_request(head, rest):
    try:
        text = head.decode('ascii')
    except UnicodeDecodeError:
        raise HttpError(400) from None
    line, *header_lines = text.split('\r\n')
    method, target = parse_request_line(line)
    request = Request(method, target, parse_headers(header_lines))
    refuse_body(request.headers, rest)
    return request


def response_head(status, length, content_type, extra=()):
    lines = [f'HTTP/1.1 {status} {REASONS[status]}',
             f'Server: {SERVER_NAME}',
             f'Date: {formatdate(usegmt=True)}',
             f'Content-Type: {content_type}',
             f'Content-Length: {length}',
             'Cache-Control: no-store',
             'X-Content-Type-Options: nosniff',
             'Connection: close', *extra]
    return ('\r\n'.join(lines) + '\r\n\r\n').encode('ascii')


def send_error(sock, status, head_only):
    body = f'{status} {REASONS[status].lower()}\n'.encode('ascii')
    extra = ('Allow: GET, HEAD',) if status == 405 else ()
    sock.sendall(response_head(status, len(body), 'text/plain; charset=utf-8', extra))
    if head_only:
        return 0
    sock.sendall(body)
    return len(body)


def send_fd(sock, fd, size):
    sent = 0
    while sent < size:
        chunk = os.read(fd, min(CHUNK, size - sent))
        if not chunk:
            raise ConnectionError('served file shrank while being sent')
        sock.sendall(chunk)
        sent += len(chunk)
    return sent


def open_route(store, target):
    """Resolve a validated route to (fd, size, content_type) or raise HttpError."""
    item = route(target)
    if item.channel:
        revision = store.current_revision()
        if revision is None:
            raise HttpError(503)
        try:
            fd, size = store.open_file(('ui', 'revisions', str(revision)) + item.parts, item.budget)
        except NotServable:
            raise HttpError(503) from None
        return fd, size, item.content_type
    try:
        fd, size = store.open_file(item.parts, item.budget)
    except OverBudget:
        raise HttpError(500) from None
    except NotServable:
        raise HttpError(404) from None
    return fd, size, item.content_type


def respond(sock, request, store):
    if request.method not in ('GET', 'HEAD'):
        raise HttpError(405)
    fd, size, content_type = open_route(store, validate_target(request.target))
    try:
        sock.sendall(response_head(200, size, content_type))
        return 200, 0 if request.method == 'HEAD' else send_fd(sock, fd, size)
    finally:
        os.close(fd)


def drain(sock):
    """Read briefly so an unread request body does not turn our reply into a reset."""
    try:
        sock.settimeout(0.5)
        for _ in range(16):
            if not sock.recv(4096):
                break
    except (OSError, ValueError):
        pass


def handle_connection(sock, client, store, log):
    method, path, status, sent, request = '-', '-', 'aborted', 0, None
    try:
        try:
            request = parse_request(*read_head(sock, time.monotonic() + HEAD_DEADLINE))
            method, path = request.method, request.target
            status, sent = respond(sock, request, store)
        except HttpError as exc:
            status = exc.status
            sent = send_error(sock, exc.status, method == 'HEAD')
            if request is None:  # refused while parsing: unread bytes may follow
                drain(sock)
    except (OSError, ValueError):
        pass
    log.write(f'{client} {printable(method, 16)} {printable(path)} {status} {sent}\n')
    log.flush()


# ---------------------------------------------------------------- server

class ChannelServer(socketserver.TCPServer):
    """Accept loop with bounded worker threads; TLS handshake happens in the worker."""

    allow_reuse_address = True

    def __init__(self, address, store, context, log=sys.stderr, max_clients=MAX_CLIENTS):
        self.address_family = socket.AF_INET6 if ':' in address[0] else socket.AF_INET
        self.store, self.context, self.log = store, context, log
        self.slots = threading.BoundedSemaphore(max_clients)
        self.workers, self.workers_lock = set(), threading.Lock()
        try:
            super().__init__(address, None)
        except BaseException:
            store.close()
            raise

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.log.write(f'{client_address[0]} - - busy 0\n')
            self.shutdown_request(request)
            return
        worker = threading.Thread(target=self._work, args=(request, client_address), daemon=True)
        with self.workers_lock:
            self.workers.add(worker)
        worker.start()

    def _work(self, request, client_address):
        sock = request
        try:
            request.settimeout(SOCKET_TIMEOUT)
            sock = self.context.wrap_socket(request, server_side=True)
            handle_connection(sock, client_address[0], self.store, self.log)
        except (OSError, ValueError):
            pass
        finally:
            self.shutdown_request(sock)
            request.close()
            self.slots.release()
            with self.workers_lock:
                self.workers.discard(threading.current_thread())

    def server_close(self):
        super().server_close()
        with self.workers_lock:
            workers = list(self.workers)
        for worker in workers:
            worker.join(SOCKET_TIMEOUT + HEAD_DEADLINE)
        self.store.close()


def tls_context(cert, key):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.options |= ssl.OP_NO_COMPRESSION | getattr(ssl, 'OP_NO_RENEGOTIATION', 0)
    context.load_cert_chain(cert, key)
    return context


def check_serve_inputs(root, cert, key):
    if os.geteuid() == 0:
        raise UsageError('refusing to serve as root; run as an unprivileged user')
    if not os.path.isdir(root):
        raise UsageError('served root is not a directory')
    check_marker(root)
    for label, path in (('certificate', cert), ('key', key)):
        if not os.path.isfile(path):
            raise UsageError(f'server {label} not found')
        if is_within(path, root) or is_within(os.path.abspath(path), os.path.abspath(root)):
            raise UsageError(f'server {label} must live outside the served root')
    if os.stat(key).st_mode & 0o077:
        raise UsageError('server key must not be readable by group or others (chmod 600)')


def build_server(root, cert, key, bind, port=DEFAULT_PORT, log=sys.stderr):
    check_serve_inputs(root, cert, key)
    context = tls_context(cert, key)
    return ChannelServer((bind, port), ServedRoot(os.path.realpath(root)), context, log)


def cmd_serve(args, out):
    server = build_server(args.root, args.cert, args.key, args.bind, args.port)
    host, port = server.server_address[:2]
    out.write(f'serving {os.path.realpath(args.root)} on https://{host}:{port}/ (TLS 1.2+)\n')
    out.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


# ---------------------------------------------------------------- CLI

def parser():
    top = argparse.ArgumentParser(prog='serve-dev-channel.py', description=__doc__.split('\n')[0])
    sub = top.add_subparsers(dest='command', required=True)
    pki = sub.add_parser('init-pki', help='create a private CA and server certificate')
    pki.add_argument('--dir', required=True, help='new private directory, outside any served root')
    pki.add_argument('--host', action='append', required=True,
                     help='server IP or DNS name for the SAN (repeatable)')
    pki.add_argument('--days', type=int, default=825)
    pki.set_defaults(func=cmd_init_pki)
    fp = sub.add_parser('fingerprint', help="print a CA's SHA-256 fingerprint and PEM")
    fp.add_argument('--ca', required=True)
    fp.set_defaults(func=cmd_fingerprint)
    srv = sub.add_parser('serve', help='serve the channel over HTTPS')
    srv.add_argument('--root', required=True)
    srv.add_argument('--cert', required=True)
    srv.add_argument('--key', required=True)
    srv.add_argument('--bind', required=True)
    srv.add_argument('--port', type=int, default=DEFAULT_PORT)
    srv.set_defaults(func=cmd_serve)
    return top


def main(argv=None, out=sys.stdout):
    args = parser().parse_args(argv)
    try:
        return args.func(args, out)
    except (UsageError, OSError, ssl.SSLError) as exc:
        sys.stderr.write(f'serve-dev-channel: error: {exc}\n')
        return 2


if __name__ == '__main__':
    sys.exit(main())
