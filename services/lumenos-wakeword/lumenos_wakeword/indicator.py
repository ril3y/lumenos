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
              'release': {'ok'}, 'toast': {'ok'}, 'voice': {'ok', 'visible'}}
VOICE_STATES = ('wake', 'listening', 'thinking', 'answered', 'error', 'idle')
REQUEST_ID = re.compile(r'[0-9a-f]{16}')
VOICE_MAX_TTL_S = 90
VOICE_TEXT = 200


def plain_text(text, limit=VOICE_TEXT):
    """Single-line printable text for the glass, at most `limit` characters."""
    text = ' '.join(''.join(c if c.isprintable() else ' ' for c in str(text)).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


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

    def voice(self, state, request_id, *, ttl_s, level=None, text=None):
        """One voice-modal state (contract section 2). Returns True only when control answered
        visible:true, i.e. the renderer ACKed exactly this state and request id. Any refusal
        (indicator_not_visible, invalid, rate_limited), a visible:false reply or a transport
        failure raises IndicatorUnavailable: the caller treats that as NOT visible."""
        if state not in VOICE_STATES:
            raise ValueError('unknown voice state')
        if not isinstance(request_id, str) or REQUEST_ID.fullmatch(request_id) is None:
            raise ValueError('request id must be 16 lowercase hex')
        value = {'op': 'voice', 'state': state, 'request_id': request_id,
                 'ttl_s': max(1, min(VOICE_MAX_TTL_S, int(ttl_s)))}
        if level is not None:
            if state != 'listening':
                raise ValueError('level is for the listening state only')
            value['level'] = round(min(1.0, max(0.0, float(level))), 3)
        if text:
            value['text'] = plain_text(text)
        reply = self.request(value)
        if reply['visible'] is not True:
            raise IndicatorUnavailable('indicator refused: indicator_not_visible')
        return True


class Lease:
    """A held indicator lease, renewed in the background. Single use: one acquire().

    Expiry is computed from the *granted* duration and from a clock reading taken BEFORE the
    request was sent (conservative). Renewal runs every granted/3 (or renew_every_s if that is
    sooner).

    Loss is terminal. The lease is lost as soon as a renewal fails OR the local (monotonic)
    expiry passes, whichever is first -- and an independent watchdog thread notices expiry even
    while a renewal request is blocked. Once lost, nothing revives it: a renewal reply that
    arrives after the previous deadline (or after loss) is discarded and loses the lease; a new
    lease needs a new Lease object and a fresh acquire(), and capture restarts only through the
    normal start path.

    on_lost callbacks run exactly once each: callbacks registered before loss run (on the
    thread that detected loss) when it happens; a callback registered after loss runs
    immediately on the registering thread. release() also runs every callback that has not run
    yet (before the adapter drops the indicator), and a callback registered on a released lease
    runs immediately: capture must never outlive its indicator."""

    WATCHDOG_POLL_S = 0.25          # bound on watchdog sleeps, so injected test clocks are honoured

    def __init__(self, client, kind, ttl_s=30, renew_every_s=None, clock=time.monotonic, on_lost=None):
        self.client, self.kind, self.ttl_s = client, kind, ttl_s
        self.renew_override = renew_every_s
        self.clock = clock
        self.lease_id = None
        self.granted = 0
        self.expires = 0.0
        self.lost = True
        self.released = False
        self.stop = threading.Event()
        self.thread = None
        self.watchdog = None
        self.on_lost = [on_lost] if on_lost else []
        self._lost_fired = False
        self._acquired = False
        self._lock = threading.Lock()

    @property
    def renew_every(self):
        base = self.granted / 3.0
        return min(base, self.renew_override) if self.renew_override is not None else base

    def _finished(self):
        """Lost or released (caller holds the lock)."""
        return self._lost_fired or self.released

    def add_on_lost(self, callback):
        """Register a loss callback. If the lease is already lost or released, the callback runs
        now, once; otherwise it runs once when loss happens. Never both, never twice."""
        with self._lock:
            run_now = self._finished()
            if not run_now:
                self.on_lost.append(callback)
        if run_now:
            self._run_callback(callback)

    def acquire(self):
        with self._lock:
            if self.released:
                raise RuntimeError('this Lease was released: create a new Lease to acquire again')
            if self._acquired:
                raise RuntimeError('a Lease is single use: create a new Lease to acquire again')
            self._acquired = True
        start = self.clock()
        lease_id, granted = self.client.lease(self.kind, self.ttl_s)
        expires = start + granted
        with self._lock:
            # released while the grant was in flight, or the grant expired on arrival: never
            # hold it (and give it back now rather than leave it to the server's TTL)
            refused = ('lease released while the grant was in flight' if self.released else
                       'indicator lease grant already expired on arrival' if self.clock() >= expires else None)
            if refused is None:
                self.lease_id, self.granted, self.expires = lease_id, granted, expires
                self.lost = False
        if refused is not None:
            try:
                self.client.release(lease_id)
            except IndicatorUnavailable:
                pass
            raise IndicatorUnavailable(refused)
        self.thread = threading.Thread(target=self._renew_loop, name='indicator-lease', daemon=True)
        self.watchdog = threading.Thread(target=self._watchdog_loop, name='indicator-lease-expiry', daemon=True)
        self.thread.start()
        self.watchdog.start()
        return self

    def valid(self):
        with self._lock:
            return not self.lost and not self._finished() and self.clock() < self.expires

    def _run_callback(self, callback):
        try:
            callback()
        except Exception:  # a failing callback must not keep the others from running
            log.exception('indicator on_lost callback failed')

    def _fire_lost(self, reason):
        with self._lock:
            if self._finished():
                return
            self._lost_fired = True
            self.lost = True
            callbacks, self.on_lost = list(self.on_lost), []
        self.stop.set()
        log.error('protected %s indicator lost (%s): recording stops', self.kind, reason)
        for callback in callbacks:
            self._run_callback(callback)

    def check_expiry(self):
        """Fire loss if the local expiry has passed. Returns True if the lease is (now) lost."""
        with self._lock:
            if self._finished():
                return self._lost_fired
            expired = self.clock() >= self.expires
        if expired:
            self._fire_lost('local expiry passed')
        return expired

    def _watchdog_loop(self):
        while not self.stop.is_set():
            if self.check_expiry():
                return
            with self._lock:
                left = self.expires - self.clock()
            self.stop.wait(max(0.0, min(left, self.WATCHDOG_POLL_S)))

    def _renew_loop(self):
        while True:
            with self._lock:
                wait = max(0.0, min(self.renew_every, self.expires - self.clock()))
            if self.stop.wait(wait):
                return
            if self.check_expiry():
                return
            with self._lock:
                if self._finished():
                    return
                lease_id = self.lease_id
            start = self.clock()
            try:
                granted = self.client.renew(lease_id, self.ttl_s)
            except IndicatorUnavailable as exc:
                self._fire_lost(str(exc))
                return
            with self._lock:
                if self._finished():
                    return                       # lost or released while the renewal was in flight
                late = self.clock() >= self.expires
                if not late:
                    self.granted = granted
                    self.expires = start + granted
            if late:
                # the old deadline passed while the renewal was blocked: the lease is gone and
                # this reply cannot revive it
                self._fire_lost('renewal reply arrived after the lease had expired')
                return

    def release(self):
        """Give the lease back. Capture must never outlive the indicator, so callbacks that have
        not run yet run here (once) BEFORE the adapter is told to drop the indicator."""
        with self._lock:
            already = self.released
            pending = [] if self._finished() else list(self.on_lost)
            self.released = True
            self.lost = True
            was, self.lease_id = self.lease_id, None
            self.on_lost = []
        self.stop.set()
        for callback in pending:
            self._run_callback(callback)
        for thread in (self.thread, self.watchdog):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=3)
        if was and not already:
            try:
                self.client.release(was)
            except IndicatorUnavailable:
                pass
