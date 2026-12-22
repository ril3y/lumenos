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


class IndicatorClient:
    def __init__(self, path, peer_uid, timeout=2.0):
        self.path, self.peer_uid, self.timeout = path, peer_uid, timeout

    @classmethod
    def from_config(cls, cfg):
        return cls(cfg['socket'], resolve_uid(cfg['peer_user']))

    def request(self, value):
        line = json.dumps(dict({'schema': 1}, **value), separators=(',', ':')).encode() + b'\n'
        if len(line) > MAX_LINE:
            raise IndicatorUnavailable('request too long')
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self.path)
            uid = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
            if uid != self.peer_uid:
                raise IndicatorUnavailable('indicator adapter peer uid %d is not the expected %d' % (uid, self.peer_uid))
            sock.sendall(line)
            data = b''
            deadline = time.monotonic() + self.timeout
            while not data.endswith(b'\n'):
                sock.settimeout(max(0.01, deadline - time.monotonic()))
                chunk = sock.recv(MAX_LINE + 1 - len(data))
                if not chunk or len(data) + len(chunk) > MAX_LINE:
                    raise IndicatorUnavailable('indicator adapter reply invalid')
                data += chunk
            reply = json.loads(data)
        except (OSError, ValueError) as exc:
            raise IndicatorUnavailable('indicator adapter unavailable at %s: %s' % (self.path, type(exc).__name__)) from None
        finally:
            sock.close()
        if not isinstance(reply, dict) or reply.get('ok') is not True:
            raise IndicatorUnavailable('indicator refused: %s' % (reply.get('error') if isinstance(reply, dict) else 'invalid'))
        return reply

    def lease(self, kind, ttl_s):
        if kind not in KINDS:
            raise ValueError('unknown indicator kind')
        reply = self.request({'op': 'lease', 'kind': kind, 'ttl_s': int(ttl_s)})
        if not isinstance(reply.get('lease_id'), str):
            raise IndicatorUnavailable('indicator lease reply invalid')
        return reply['lease_id']

    def renew(self, lease_id, ttl_s):
        self.request({'op': 'renew', 'lease_id': lease_id, 'ttl_s': int(ttl_s)})

    def release(self, lease_id):
        self.request({'op': 'release', 'lease_id': lease_id})

    def toast(self, text, *, ttl_s=5, level='info', slot='status'):
        self.request({'op': 'toast', 'slot': slot, 'text': text, 'level': level, 'ttl_s': int(ttl_s)})


class Lease:
    """A held indicator lease, renewed in the background. valid() is False as soon as a
    renewal fails or the local copy of the expiry passes, whichever is first."""

    def __init__(self, client, kind, ttl_s=30, renew_every_s=None, clock=time.monotonic):
        self.client, self.kind, self.ttl_s = client, kind, ttl_s
        self.renew_every = renew_every_s if renew_every_s is not None else ttl_s / 3.0
        self.clock = clock
        self.lease_id = None
        self.expires = 0.0
        self.lost = True
        self.stop = threading.Event()
        self.thread = None

    def acquire(self):
        start = self.clock()
        self.lease_id = self.client.lease(self.kind, self.ttl_s)
        self.expires = start + self.ttl_s
        self.lost = False
        self.stop.clear()
        self.thread = threading.Thread(target=self._renew_loop, name='indicator-lease', daemon=True)
        self.thread.start()
        return self

    def valid(self):
        return not self.lost and self.clock() < self.expires

    def _renew_loop(self):
        while not self.stop.wait(self.renew_every):
            start = self.clock()
            try:
                self.client.renew(self.lease_id, self.ttl_s)
                self.expires = start + self.ttl_s
            except IndicatorUnavailable as exc:
                self.lost = True
                log.error('protected %s indicator lost (%s): recording stops', self.kind, exc)
                return

    def release(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=3)
        was = self.lease_id
        self.lost, self.lease_id = True, None
        if was:
            try:
                self.client.release(was)
            except IndicatorUnavailable:
                pass

