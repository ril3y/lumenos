"""Outbound HTTP only: the voice bridge, and (transitional) Display API toasts.

Nothing here listens on a socket. Each POST has a connect timeout and a total deadline,
never follows redirects, ignores proxy environment variables, and is never retried:
a failed bridge POST opens a backoff window (doubling, capped) during which requests are
dropped with a toast instead of piling up.
"""
import ipaddress
import json
import logging
import os
import secrets
import socket
import ssl
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger('lumenos-wakeword')
MAX_REPLY = 16384
MAX_HEAD = 8192


class NetError(Exception):
    pass


def credential(name):
    """A systemd credential (ImportCredential=lumenos-wakeword.*), or None."""
    base = os.environ.get('CREDENTIALS_DIRECTORY')
    if not base:
        return None
    path = Path(base) / name
    try:
        value = path.read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError):
        return None
    return value if value and value.isprintable() and len(value) <= 512 else None


def tls_context(ca_file):
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if ca_file:
        ctx.load_verify_locations(cafile=ca_file)
    return ctx


def _resolve(host, port, deadline, clock):
    """getaddrinfo cannot be given a timeout: run it on a helper thread bounded by the deadline."""
    try:
        return [(socket.AF_INET6 if ':' in host else socket.AF_INET, ipaddress.ip_address(host).compressed)]
    except ValueError:
        pass
    result = []

    def work():
        try:
            result.extend((i[0], i[4][0]) for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except OSError:
            pass
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(max(0.0, deadline - clock()))
    if thread.is_alive():
        raise NetError('timeout')
    if not result:
        raise NetError('dns')
    return result


def _remaining(deadline, clock):
    left = deadline - clock()
    if left <= 0:
        raise NetError('timeout')
    return left


def _parse_head(head):
    lines = head.split(b'\r\n')
    parts = lines[0].split(b' ', 2)
    if len(parts) < 2 or not parts[0].startswith(b'HTTP/1.') or not parts[1].isdigit() or len(parts[1]) != 3:
        raise NetError('bad_response')
    length = None
    for line in lines[1:]:
        name, _, value = line.partition(b':')
        if name.strip().lower() == b'content-length':
            value = value.strip()
            if not value.isdigit():
                raise NetError('bad_response')
            length = int(value)
    return int(parts[1]), length


def post(url, body, headers, *, connect_timeout, timeout, ca_file=None, clock=time.monotonic):
    """One POST, no retry, no redirect, HTTP/1.1 with Connection: close.

    `timeout` is a TOTAL deadline over DNS, connect, TLS handshake, sending, the response
    head and the body: every blocking step gets only what is left of it, so a peer that
    drips bytes cannot stretch the call. Returns (status, body <= MAX_REPLY)."""
    deadline = clock() + timeout
    parts = urlsplit(url)
    host, tls = parts.hostname, parts.scheme == 'https'
    port = parts.port or (443 if tls else 80)
    sock = None
    try:
        for family, address in _resolve(host, port, deadline, clock):
            try:
                sock = socket.socket(family, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
                sock.settimeout(min(connect_timeout, _remaining(deadline, clock)))
                sock.connect((address, port))
                break
            except OSError:
                sock.close()
                sock = None
        if sock is None:
            raise NetError('connect')
        if tls:
            sock.settimeout(_remaining(deadline, clock))
            sock = tls_context(ca_file).wrap_socket(sock, server_hostname=host)
        target = parts.path or '/'
        hostport = host if parts.port is None else '%s:%d' % (host, parts.port)
        if ':' in host and not host.startswith('['):
            hostport = '[%s]' % host if parts.port is None else '[%s]:%d' % (host, parts.port)
        head = ['POST %s HTTP/1.1' % target, 'Host: ' + hostport, 'Connection: close',
                'Content-Length: %d' % len(body)]
        head += ['%s: %s' % (k, v) for k, v in headers.items() if k.lower() not in ('host', 'connection', 'content-length')]
        payload = memoryview(('\r\n'.join(head) + '\r\n\r\n').encode('latin-1') + bytes(body))
        while payload:
            sock.settimeout(_remaining(deadline, clock))
            payload = payload[sock.send(payload[:65536]):]
        data = bytearray()
        status = length = None
        while True:
            sock.settimeout(_remaining(deadline, clock))
            chunk = sock.recv(16384)
            if not chunk:
                break
            data += chunk
            if status is None:
                end = data.find(b'\r\n\r\n')
                if end < 0:
                    if len(data) > MAX_HEAD:
                        raise NetError('bad_response')
                    continue
                status, length = _parse_head(bytes(data[:end]))
                data = data[end + 4:]
            if length is not None and len(data) >= length or len(data) > MAX_REPLY:
                break
        if status is None:
            raise NetError('bad_response')
        if length is not None and len(data) < length:
            raise NetError('short_body')
        return status, bytes(data[:MAX_REPLY])
    except (socket.timeout, TimeoutError):
        raise NetError('timeout') from None
    except (OSError, ssl.SSLError, UnicodeError) as exc:
        raise NetError(type(exc).__name__) from None
    finally:
        if sock is not None:
            sock.close()


class Backoff:
    def __init__(self, low, high, clock=time.monotonic):
        self.low, self.high, self.clock = low, high, clock
        self.delay = 0.0
        self.until = 0.0

    def blocked(self):
        return self.clock() < self.until

    def failure(self):
        self.delay = self.low if not self.delay else min(self.high, self.delay * 2)
        self.until = self.clock() + self.delay

    def success(self):
        self.delay = 0.0
        self.until = 0.0


WAIT_STATUSES = ('answered', 'not_understood', 'busy', 'error')


def parse_wait_reply(body, request_id):
    """The bridge's wait-mode reply: {"status","request_id","transcript","reason"}. Returns a
    dict, or None if it is not exactly that shape for this request."""
    try:
        value = json.loads(bytes(body).decode('utf-8'))
    except (ValueError, UnicodeError):
        return None
    if not isinstance(value, dict) or value.get('status') not in WAIT_STATUSES or value.get('request_id') != request_id:
        return None
    out = {'status': value['status'], 'request_id': request_id}
    for key, limit in (('transcript', 300), ('reason', 120)):
        item = value.get(key)
        if item is None:
            out[key] = None
        elif isinstance(item, str) and len(item) <= limit:
            out[key] = item
        else:
            return None
    return out


class BridgeClient:
    """POST one request WAV to the voice bridge. send() returns a short outcome code;
    deliver() returns (outcome, reply) where reply is the parsed wait-mode body or None.

    Outcomes: answered | not_understood | busy | error (wait mode, HTTP 200 from the bridge),
    sent (202: an older bridge without wait mode), bad_reply (200 that is not the wait shape),
    bridge_busy (429), refused (other HTTP status), failed (network), backoff, not_configured."""

    def __init__(self, cfg, *, poster=post, clock=time.monotonic):
        self.cfg = cfg
        self.poster = poster
        self.backoff = Backoff(cfg['backoff_min_s'], cfg['backoff_max_s'], clock)
        self.token = credential('lumenos-wakeword.bridge-token')

    @property
    def configured(self):
        return bool(self.cfg['url'])

    def send(self, wav, request_id, score):
        return self.deliver(wav, request_id, score)[0]

    def deliver(self, wav, request_id, score):
        if not self.configured:
            return 'not_configured', None
        if self.backoff.blocked():
            return 'backoff', None
        headers = {'Content-Type': 'audio/wav', 'X-Lumen-Request-Id': request_id,
                   'X-Lumen-Wake-Score': '%.3f' % score, 'X-Lumen-Source': 'mirror',
                   'User-Agent': 'lumenos-wakeword/1'}
        if self.cfg.get('wait'):
            headers['X-Lumen-Wait'] = '1'
        if self.token:
            headers['Authorization'] = 'Bearer ' + self.token
        try:
            status, body = self.poster(self.cfg['url'], wav, headers, connect_timeout=self.cfg['connect_timeout_s'],
                                       timeout=self.cfg['timeout_s'], ca_file=self.cfg['ca_file'])
        except NetError as exc:
            self.backoff.failure()
            log.warning('bridge post failed (%s); backing off %.0fs', exc, self.backoff.delay)
            return 'failed', None
        if status == 200 and self.cfg.get('wait'):
            self.backoff.success()
            reply = parse_wait_reply(body, request_id)
            if reply is None:
                log.warning('bridge wait reply is not {"status","request_id","transcript","reason"} for this request')
                return 'bad_reply', None
            return reply['status'], reply
        if 200 <= status < 300:
            self.backoff.success()
            return 'sent', None
        if status == 429:
            return 'bridge_busy', None          # one request at a time on the bridge: no backoff
        self.backoff.failure()
        log.warning('bridge answered HTTP %d; backing off %.0fs', status, self.backoff.delay)
        return 'refused', None


class LogNotifier:
    def __init__(self):
        self.sent = []

    def toast(self, text, *, ttl_s=5, level='info', slot='status'):
        log.info('toast[%s]: %s', slot, text)
        self.sent.append((slot, text, ttl_s, level))


class LocalNotifier:
    """Ordinary toasts through control's UID-scoped local adapter (INDICATOR-PROTOCOL.md).
    Fire-and-forget on a worker thread; a missing adapter only costs the toast."""

    def __init__(self, client):
        self.client = client

    def toast(self, text, *, ttl_s=5, level='info', slot='status'):
        def send():
            try:
                self.client.toast(text, ttl_s=ttl_s, level=level, slot=slot)
            except Exception as exc:          # noqa: BLE001 - feedback only, never fatal
                log.info('toast[%s] not shown (%s): %s', slot, exc, text)
        threading.Thread(target=send, daemon=True).start()


class HttpsNotifier:
    """TRANSITIONAL: toasts via POST /v1/notify with a cards:write key, for attended bring-up.

    notify.url is not verified to be this Mirror: config can point it anywhere, so this is
    NOT a guaranteed-local path, and a toast is never the protected microphone indicator
    (toasts can expire, be evicted by the 3-toast limit, or be invisible while the screen
    sleeps). The key is a systemd credential, never in the config.
    """

    def __init__(self, cfg, *, poster=post, key=None, clock=time.monotonic):
        self.cfg, self.poster, self.clock = cfg, poster, clock
        self.key = key if key is not None else credential('lumenos-wakeword.control-key')
        self.last = {}
        self.lock = threading.Lock()
        if not self.key:
            log.warning('notify backend "https-transitional" has no lumenos-wakeword.control-key credential; toasts go to the log')

    def toast(self, text, *, ttl_s=5, level='info', slot='status'):
        now = self.clock()
        with self.lock:
            if self.last.get(slot) == text and now - self.last.get(slot + ':t', -1e9) < 2:
                return
            self.last[slot], self.last[slot + ':t'] = text, now
        if not self.key:
            log.info('toast[%s]: %s', slot, text)
            return
        body = json.dumps({'schema': 1, 'id': 'wakeword-' + slot, 'type': 'notify', 'replace': True,
                           'ttl_s': int(ttl_s), 'source': 'Wake word',
                           'content': {'text': text, 'level': level}}).encode()
        headers = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.key,
                   'Idempotency-Key': 'ww-' + secrets.token_hex(12)}
        threading.Thread(target=self._send, args=(body, headers), daemon=True).start()

    def _send(self, body, headers):
        try:
            status, _ = self.poster(self.cfg['url'].rstrip('/') + '/v1/notify', body, headers,
                                    connect_timeout=2, timeout=4, ca_file=self.cfg['ca_file'])
            if status >= 300:
                log.warning('toast refused: HTTP %d', status)
        except NetError as exc:
            log.warning('toast failed: %s', exc)


def make_notifier(cfg, indicator_cfg=None):
    if cfg['backend'] == 'https-transitional':
        return HttpsNotifier(cfg)
    if cfg['backend'] == 'local':
        from .indicator import IndicatorClient, IndicatorUnavailable
        try:
            return LocalNotifier(IndicatorClient.from_config(indicator_cfg))
        except IndicatorUnavailable as exc:
            log.warning('local toast adapter unavailable (%s); toasts go to the log', exc)
    return LogNotifier()
