"""Client for control's UID-scoped local indicator adapter (INDICATOR-PROTOCOL.md).

One AF_UNIX stream connection per request, one JSON line each way. The adapter (control
side, owned by code-lulu) authenticates this service by SO_PEERCRED; this client checks the
adapter's peer UID in return, so a socket planted by someone else is never trusted.

A *lease* is the protected microphone/recording indicator: while it is valid the platform
guarantees a non-dismissible, non-evictable indicator above agent content. Collection and
sample recording FAIL CLOSED without one. A toast is ordinary feedback only.
"""
import json
import logging
import pwd
import re
import socket
import struct
import threading
import time

log = logging.getLogger('lumenos-wakeword')
MAX_LINE = 4096
KINDS = ('mic-recording', 'mic-listening')


class IndicatorUnavailable(Exception):
    pass


def resolve_uid(user):
    try:
        return pwd.getpwnam(user).pw_uid
    except KeyError:
        raise IndicatorUnavailable('indicator adapter user %r does not exist' % user) from None


LEASE_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
MAX_TTL_S = 120
REPLY_KEYS = {'lease': {'ok', 'lease_id', 'ttl_s'}, 'renew': {'ok', 'lease_id', 'ttl_s'},
              'release': {'ok'}, 'toast': {'ok'}}


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError('duplicate key')
        out[key] = value
    return out


def _strict_int(value, low, high):
    return type(value) is int and low <= value <= high


class IndicatorClient:
    def __init__(self, path, peer_uid, timeout=2.0, clock=time.monotonic):
        self.path, self.peer_uid, self.timeout, self.clock = path, peer_uid, timeout, clock

    @classmethod
    def from_config(cls, cfg):
        return cls(cfg['socket'], resolve_uid(cfg['peer_user']))

    def _remaining(self, deadline):
        left = deadline - self.clock()
        if left <= 0:
            raise socket.timeout('indicator request deadline passed')
        return left

    def request(self, value):
        """One request/reply under ONE monotonic deadline covering connect, send and every read.
        The reply must be exactly one JSON object line: no duplicate keys, no trailing bytes,
        only the fields the protocol defines for this op."""
        op = value.get('op')
        line = json.dumps(dict({'schema': 1}, **value), separators=(',', ':')).encode() + b'\n'
        if len(line) > MAX_LINE:
            raise IndicatorUnavailable('request too long')
        deadline = self.clock() + self.timeout
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        try:
            sock.settimeout(self._remaining(deadline))
            sock.connect(self.path)
            uid = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
            if uid != self.peer_uid:
                raise IndicatorUnavailable('indicator adapter peer uid %d is not the expected %d' % (uid, self.peer_uid))
            sock.settimeout(self._remaining(deadline))
            sock.sendall(line)
            data = b''
            while b'\n' not in data:
                sock.settimeout(self._remaining(deadline))
                chunk = sock.recv(MAX_LINE + 1 - len(data))
                if not chunk or len(data) + len(chunk) > MAX_LINE:
                    raise IndicatorUnavailable('indicator adapter reply invalid')
                data += chunk
            if data.index(b'\n') != len(data) - 1:
                raise IndicatorUnavailable('indicator adapter reply has trailing content')
            reply = json.loads(data.decode('utf-8'), object_pairs_hook=_no_duplicates)
        except (OSError, ValueError, UnicodeError) as exc:
            raise IndicatorUnavailable('indicator adapter unavailable at %s: %s' % (self.path, type(exc).__name__)) from None
        finally:
            sock.close()
        if not isinstance(reply, dict) or type(reply.get('ok')) is not bool:
            raise IndicatorUnavailable('indicator reply invalid')
        if reply['ok'] is not True:
            if set(reply) != {'ok', 'error'} or not isinstance(reply['error'], str) or len(reply['error']) > 64:
                raise IndicatorUnavailable('indicator reply invalid')
            raise IndicatorUnavailable('indicator refused: %s' % reply['error'])
        if set(reply) != REPLY_KEYS.get(op, {'ok'}):
            raise IndicatorUnavailable('indicator reply fields invalid')
        return reply

    def _grant(self, reply, requested, lease_id=None):
        lid, ttl = reply['lease_id'], reply['ttl_s']
        if not isinstance(lid, str) or LEASE_ID.fullmatch(lid) is None:
            raise IndicatorUnavailable('indicator lease id invalid')
        if lease_id is not None and lid != lease_id:
            raise IndicatorUnavailable('indicator renewed a different lease')
        if not _strict_int(ttl, 1, min(int(requested), MAX_TTL_S)):
            raise IndicatorUnavailable('indicator lease duration invalid')
        return lid, ttl

    def lease(self, kind, ttl_s):
        """Returns (lease_id, granted_ttl_s). The grant may be shorter than requested, never longer."""
        if kind not in KINDS:
            raise ValueError('unknown indicator kind')
        return self._grant(self.request({'op': 'lease', 'kind': kind, 'ttl_s': int(ttl_s)}), ttl_s)

    def renew(self, lease_id, ttl_s):
        """Returns the granted ttl_s; the reply must name the same lease."""
        return self._grant(self.request({'op': 'renew', 'lease_id': lease_id, 'ttl_s': int(ttl_s)}), ttl_s, lease_id)[1]

    def release(self, lease_id):
        self.request({'op': 'release', 'lease_id': lease_id})

    def toast(self, text, *, ttl_s=5, level='info', slot='status'):
        self.request({'op': 'toast', 'slot': slot, 'text': text, 'level': level, 'ttl_s': int(ttl_s)})


class Lease:
    """A held indicator lease, renewed in the background.

    Expiry is computed from the *granted* duration and from a clock reading taken BEFORE the
    request was sent (conservative). Renewal runs every granted/3 (or renew_every_s if that is
    sooner). valid() is False as soon as a renewal fails or the local expiry passes, whichever
    is first; on_lost callbacks then run once on the lease thread (used to stop capture
    independently of a reader that may be blocked)."""

    def __init__(self, client, kind, ttl_s=30, renew_every_s=None, clock=time.monotonic, on_lost=None):
        self.client, self.kind, self.ttl_s = client, kind, ttl_s
        self.renew_override = renew_every_s
        self.clock = clock
        self.lease_id = None
        self.granted = 0
        self.expires = 0.0
        self.lost = True
        self.stop = threading.Event()
        self.thread = None
        self.on_lost = [on_lost] if on_lost else []
        self._lost_fired = False
        self._lock = threading.Lock()

    @property
    def renew_every(self):
        base = self.granted / 3.0
        return min(base, self.renew_override) if self.renew_override is not None else base

    def add_on_lost(self, callback):
        self.on_lost.append(callback)
        if self.lease_id is not None and not self.valid():
            self._fire_lost('already lost')

    def acquire(self):
        start = self.clock()
        self.lease_id, self.granted = self.client.lease(self.kind, self.ttl_s)
        self.expires = start + self.granted
        self.lost = False
        self._lost_fired = False
        self.stop.clear()
        self.thread = threading.Thread(target=self._renew_loop, name='indicator-lease', daemon=True)
        self.thread.start()
        return self

    def valid(self):
        return not self.lost and self.clock() < self.expires

    def _fire_lost(self, reason):
        with self._lock:
            if self._lost_fired:
                return
            self._lost_fired = True
        self.lost = True
        log.error('protected %s indicator lost (%s): recording stops', self.kind, reason)
        for callback in list(self.on_lost):
            try:
                callback()
            except Exception:  # a failing callback must not keep the others from running
                log.exception('indicator on_lost callback failed')

    def _renew_loop(self):
        while True:
            wait = max(0.0, min(self.renew_every, self.expires - self.clock()))
            if self.stop.wait(wait):
                return
            start = self.clock()
            if start >= self.expires:
                self._fire_lost('local expiry passed')
                return
            try:
                granted = self.client.renew(self.lease_id, self.ttl_s)
            except IndicatorUnavailable as exc:
                self._fire_lost(str(exc))
                return
            if self.stop.is_set():
                return
            self.granted = granted
            self.expires = start + granted

    def release(self):
        self.stop.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=3)
        was = self.lease_id
        self.lost, self.lease_id = True, None
        if was:
            try:
                self.client.release(was)
            except IndicatorUnavailable:
                pass
