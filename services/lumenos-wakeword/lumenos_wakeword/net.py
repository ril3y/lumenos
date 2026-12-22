"""Outbound HTTP only: the voice bridge and the Mirror's own Display API (toasts).

Nothing here listens on a socket. Each POST has a connect timeout and a total deadline,
never follows redirects, ignores proxy environment variables, and is never retried:
a failed bridge POST opens a backoff window (doubling, capped) during which requests are
dropped with a toast instead of piling up.
"""
import http.client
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


def post(url, body, headers, *, connect_timeout, timeout, ca_file=None, clock=time.monotonic):
    """One POST, no retry, no redirect. Returns (status, reply bytes <= MAX_REPLY)."""
    parts = urlsplit(url)
    deadline = clock() + timeout
    path = parts.path or '/'
    if parts.scheme == 'https':
        conn = http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=connect_timeout,
                                           context=tls_context(ca_file))
    else:
        conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=connect_timeout)
    try:
        conn.connect()
        remaining = deadline - clock()
        if remaining <= 0:
            raise NetError('timeout')
        conn.sock.settimeout(remaining)
        conn.request('POST', path, body=bytes(body), headers=dict(headers, **{'Content-Length': str(len(body))}))
        conn.sock.settimeout(max(0.05, deadline - clock()))
        reply = conn.getresponse()
        data = reply.read(MAX_REPLY + 1)
        if clock() > deadline:
            raise NetError('timeout')
        return reply.status, data[:MAX_REPLY]
    except (socket.timeout, TimeoutError):
        raise NetError('timeout') from None
    except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
        raise NetError(type(exc).__name__) from None
    finally:
        conn.close()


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


class BridgeClient:
    """POST one request WAV to the voice bridge. Returns a short outcome code."""

    def __init__(self, cfg, *, poster=post, clock=time.monotonic):
        self.cfg = cfg
        self.poster = poster
        self.backoff = Backoff(cfg['backoff_min_s'], cfg['backoff_max_s'], clock)
        self.token = credential('lumenos-wakeword.bridge-token')

    @property
    def configured(self):
        return bool(self.cfg['url'])

    def send(self, wav, request_id, score):
        if not self.configured:
            return 'not_configured'
        if self.backoff.blocked():
            return 'backoff'
        headers = {'Content-Type': 'audio/wav', 'X-Lumen-Request-Id': request_id,
                   'X-Lumen-Wake-Score': '%.3f' % score, 'X-Lumen-Source': 'mirror',
                   'User-Agent': 'lumenos-wakeword/1'}
        if self.token:
            headers['Authorization'] = 'Bearer ' + self.token
        try:
            status, _ = self.poster(self.cfg['url'], wav, headers, connect_timeout=self.cfg['connect_timeout_s'],
                                    timeout=self.cfg['timeout_s'], ca_file=self.cfg['ca_file'])
        except NetError as exc:
            self.backoff.failure()
            log.warning('bridge post failed (%s); backing off %.0fs', exc, self.backoff.delay)
            return 'failed'
        if 200 <= status < 300:
            self.backoff.success()
            return 'sent'
        self.backoff.failure()
        log.warning('bridge answered HTTP %d; backing off %.0fs', status, self.backoff.delay)
        return 'refused'


class LogNotifier:
    def __init__(self):
        self.sent = []

    def toast(self, text, *, ttl_s=5, level='info', slot='status'):
        log.info('toast[%s]: %s', slot, text)
        self.sent.append((slot, text, ttl_s, level))

    def clear_all(self):
        self.sent.append(('clear', None, 0, None))


class ControlNotifier:
    """Toasts through the Mirror's own Display API (POST /v1/notify, cards:write key).

    The key is a systemd credential, never in the config. The URL is the control origin,
    i.e. the Mirror's own address: the kernel delivers that over loopback, so it never
    leaves the device, and this service adds no listener of its own. Sent from a worker
    thread so a slow control server cannot stall audio capture.
    """

    def __init__(self, cfg, *, poster=post, key=None, clock=time.monotonic):
        self.cfg, self.poster, self.clock = cfg, poster, clock
        self.key = key if key is not None else credential('lumenos-wakeword.control-key')
        self.last = {}
        self.lock = threading.Lock()
        if not self.key:
            log.warning('notify backend "control" has no lumenos-wakeword.control-key credential; toasts go to the log')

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

    def clear_all(self):
        """Remove this key's toasts now (e.g. the collect-mode indicator on shutdown)."""
        if self.key:
            self._send(b'{}', {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.key,
                               'Idempotency-Key': 'ww-' + secrets.token_hex(12)}, path='/v1/clear')

    def _send(self, body, headers, path='/v1/notify'):
        try:
            status, _ = self.poster(self.cfg['url'].rstrip('/') + path, body, headers,
                                    connect_timeout=2, timeout=4, ca_file=self.cfg['ca_file'])
            if status >= 300:
                log.warning('toast refused: HTTP %d', status)
        except NetError as exc:
            log.warning('toast failed: %s', exc)


def make_notifier(cfg):
    return ControlNotifier(cfg) if cfg['backend'] == 'control' else LogNotifier()
