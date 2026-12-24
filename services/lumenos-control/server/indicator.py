"""Wake-word indicator adapter (services/lumenos-wakeword/INDICATOR-PROTOCOL.md).

The platform-owned microphone glyph and the voice modal. Control publishes both in the kiosk
feed; the renderer ACKs what it actually drew over the kiosk principal. A lease or a voice
state is confirmed to the wake-word daemon only against a fresh ACK of the current sequence.

Two halves:
- Indicator: transport-neutral state (leases, voice state, renderer ACK). Injected clock.
- serve(): the AF_UNIX listener /run/lumenos-indicator/wakeword.sock, SO_PEERCRED uid ==
  lumenos-wakeword. One JSON line in, one out, each <= 4096 bytes. Not the kiosk socket,
  never on the network, not owner authority and not a cards:write grant.
"""
import asyncio
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import struct
import time

MAX_LINE = 4096
KINDS = ('mic-recording', 'mic-listening')     # recording wins when both are held
VOICE_STATES = ('wake', 'listening', 'thinking', 'answered', 'error', 'idle')
ACK_FRESH_S = 2.0           # a lease/voice confirmation needs a renderer ACK at most this old
ACK_WAIT_S = 1.5            # how long one request waits for the renderer to ACK a change
LEVEL_INTERVAL_S = 0.1      # level updates are coalesced to at most 10 per second in the feed
MAX_LEASES = 4
LEASE_TTL = (5, 120)
VOICE_TTL = (1, 90)
TOAST_TTL = (5, 30)
TEXT_MAX = 200
REQUEST_ID = re.compile(r'[0-9a-f]{16}\Z')
LEASE_ID = re.compile(r'[A-Za-z0-9_-]{1,64}\Z')
UI_STATE = Path('/run/lumenos/ui/state.json')
UI_STATE_FRESH_S = 10.0
SHAPES = {
    'lease': ({'schema', 'op', 'kind', 'ttl_s'}, set()),
    'renew': ({'schema', 'op', 'lease_id', 'ttl_s'}, set()),
    'release': ({'schema', 'op', 'lease_id'}, set()),
    'toast': ({'schema', 'op', 'slot', 'text', 'level', 'ttl_s'}, set()),
    'voice': ({'schema', 'op', 'state', 'request_id', 'ttl_s'}, {'level', 'text'}),
}


class IndicatorError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def require(test, code='invalid'):
    if not test:
        raise IndicatorError(code)


def _pairs(rows):
    out = {}
    for key, value in rows:
        require(key not in out)
        out[key] = value
    return out


def _constant(_):
    raise IndicatorError('invalid')


def parse_line(raw):
    """Exactly one UTF-8 JSON object line, no duplicate keys, no NaN/Infinity, fixed fields per op."""
    require(isinstance(raw, bytes) and 2 <= len(raw) <= MAX_LINE and raw.endswith(b'\n') and raw.count(b'\n') == 1)
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs, parse_constant=_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise IndicatorError('invalid') from None
    require(isinstance(value, dict) and type(value.get('schema')) is int and value['schema'] == 1)
    op = value.get('op')
    require(isinstance(op, str) and op in SHAPES)
    needed, optional = SHAPES[op]
    require(needed <= set(value) <= needed | optional)
    return value


def strict_int(value, low, high):
    return type(value) is int and low <= value <= high


def plain_text(value):
    return isinstance(value, str) and 0 < len(value) <= TEXT_MAX and value.isprintable() and value.strip() == value


def display_asleep(path=UI_STATE, *, owners=None, utc=time.time):
    """True only when the shared UI state (written by the mirror UI worker from lumenos-dim's
    policy) is fresh, trusted and says the display is not awake. Unknown counts as awake, the
    same fail-awake rule lumenos-dim uses."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 16384 or info.st_mode & 0o022:
            return False
        if owners is not None and info.st_uid not in owners:
            return False
        value = json.loads(os.read(fd, 16385), parse_constant=_constant)
        ts = value.get('ts') if isinstance(value, dict) else None
        if type(ts) not in (int, float) or not math.isfinite(ts) or abs(utc() - ts) > UI_STATE_FRESH_S:
            return False
        return value.get('awake') is False
    except (OSError, ValueError, IndicatorError):
        return False
    finally:
        os.close(fd)


class Indicator:
    """Lease/voice/ACK state. Sequences start from a per-process random base so an ACK from a
    renderer that saw a previous daemon can never confirm this one's state."""

    def __init__(self, *, clock=time.monotonic, utc=time.time, asleep=lambda: False, toast=None):
        self.clock = clock
        self.utc = utc
        self.asleep = asleep
        self.publish_toast = toast
        self.indicator_seq = secrets.randbelow(2 ** 31)
        self.voice_seq = secrets.randbelow(2 ** 31)
        self.kind = None
        self.leases = {}
        self.ended = {}                 # recently expired lease ids -> True (lease_expired)
        self.voice = None               # {'state','request_id','text','level','expires'}
        self.level_pending = None
        self.level_at = -math.inf
        self.ack = None                 # {'indicator_seq','voice_seq','visible','at'}
        self.last_wake_utc = None
        self.last_result = None
        self.buckets = {}
        self.ack_wait_s = ACK_WAIT_S
        self._event = None

    # ---- state ----
    def _refresh_kind(self):
        kinds = {row['kind'] for row in self.leases.values()}
        kind = 'mic-recording' if 'mic-recording' in kinds else 'mic-listening' if kinds else None
        if kind != self.kind:
            self.kind = kind
            self.indicator_seq += 1

    def _end(self, lease_id):
        self.leases.pop(lease_id, None)
        self.ended[lease_id] = True
        while len(self.ended) > 64:
            self.ended.pop(next(iter(self.ended)))

    def sweep(self):
        now = self.clock()
        for lease_id, row in list(self.leases.items()):
            if row['expires'] <= now:
                self._end(lease_id)
        self._refresh_kind()
        if self.voice is not None and self.voice['expires'] <= now:
            # Dead-man: the daemon stopped updating, so the modal goes away.
            if self.voice['state'] in ('wake', 'listening', 'thinking'):
                self.last_result = 'expired'
            self._set_voice(None)
        if self.level_pending is not None and now - self.level_at >= LEVEL_INTERVAL_S and self.voice is not None:
            self.voice['level'] = self.level_pending
            self.level_pending = None
            self.level_at = now

    def _set_voice(self, value):
        self.voice = value
        self.level_pending = None
        self.voice_seq += 1

    def active(self):
        self.sweep()
        return self.kind is not None or self.voice is not None

    def feed(self):
        """The two objects added to the kiosk /display reply (and served alone on /indicator)."""
        self.sweep()
        voice = self.voice or {}
        return {'indicator': {'kind': self.kind, 'seq': self.indicator_seq},
                'voice': {'state': voice.get('state', 'idle'), 'request_id': voice.get('request_id'),
                          'text': voice.get('text'), 'level': voice.get('level'), 'seq': self.voice_seq}}

    def status(self):
        """Owner status: no transcript or bridge text, ever."""
        self.sweep()
        return {'indicator': self.kind, 'voice': self.voice['state'] if self.voice else 'idle',
                'renderer_ack_fresh': self._fresh(), 'last_wake_utc': self.last_wake_utc, 'last_result': self.last_result}

    # ---- renderer ACK ----
    def acknowledge(self, indicator_seq, voice_seq, visible):
        require(strict_int(indicator_seq, 0, 2 ** 53) and strict_int(voice_seq, 0, 2 ** 53) and type(visible) is bool)
        self.ack = {'indicator_seq': indicator_seq, 'voice_seq': voice_seq, 'visible': visible, 'at': self.clock()}
        if self._event is not None:
            self._event.set()
            self._event = None

    def _fresh(self):
        return self.ack is not None and 0 <= self.clock() - self.ack['at'] <= ACK_FRESH_S

    def indicator_visible(self):
        self.sweep()
        return self._fresh() and self.ack['visible'] and self.ack['indicator_seq'] == self.indicator_seq

    def voice_visible(self, seq):
        self.sweep()
        return (self._fresh() and self.ack['visible'] and seq == self.voice_seq and self.ack['voice_seq'] == seq
                and self.ack['indicator_seq'] == self.indicator_seq)

    async def _wait(self, predicate, timeout=None):
        deadline = self.clock() + (self.ack_wait_s if timeout is None else timeout)
        while True:
            if predicate():
                return True
            left = deadline - self.clock()
            if left <= 0:
                return False
            if self._event is None:
                self._event = asyncio.Event()
            event = self._event
            try:
                await asyncio.wait_for(event.wait(), min(left, 0.25))
            except (asyncio.TimeoutError, TimeoutError):
                pass

    def _rate(self, key, capacity, per_second):
        now = self.clock()
        value, when = self.buckets.get(key, (capacity, now))
        value = min(capacity, value + max(0.0, now - when) * per_second)
        require(value >= 1, 'rate_limited')
        self.buckets[key] = (value - 1, now)

    # ---- ops ----
    async def handle(self, value):
        op = value['op']
        self._rate('ops', 40, 20)
        if op == 'lease':
            return await self.lease(value['kind'], value['ttl_s'])
        if op == 'renew':
            return await self.renew(value['lease_id'], value['ttl_s'])
        if op == 'release':
            return self.release(value['lease_id'])
        if op == 'toast':
            return self.toast(value['slot'], value['text'], value['level'], value['ttl_s'])
        return await self.set_voice(value)

    def _recording_needs_awake(self, kind):
        # Screen asleep: there is no display wake path from control (lumenos-dim has no input for
        # it), so a recording lease is refused rather than claimed visible on a dark panel.
        require(not (kind == 'mic-recording' and self.asleep()), 'indicator_not_visible')

    async def lease(self, kind, ttl_s):
        require(kind in KINDS and strict_int(ttl_s, *LEASE_TTL))
        self.sweep()
        require(len(self.leases) < MAX_LEASES, 'indicator_unavailable')
        self._recording_needs_awake(kind)
        lease_id = secrets.token_urlsafe(24)
        self.leases[lease_id] = {'kind': kind, 'expires': self.clock() + ttl_s}
        self._refresh_kind()
        if not await self._wait(self.indicator_visible) or lease_id not in self.leases:
            self.leases.pop(lease_id, None)
            self._refresh_kind()
            raise IndicatorError('indicator_not_visible')
        return {'ok': True, 'lease_id': lease_id, 'ttl_s': ttl_s}

    async def renew(self, lease_id, ttl_s):
        require(isinstance(lease_id, str) and LEASE_ID.fullmatch(lease_id) and strict_int(ttl_s, *LEASE_TTL))
        self.sweep()
        row = self.leases.get(lease_id)
        require(row is not None, 'lease_expired' if lease_id in self.ended else 'lease_unknown')
        try:
            self._recording_needs_awake(row['kind'])
        except IndicatorError:
            self._end(lease_id)
            self._refresh_kind()
            raise
        row['expires'] = max(row['expires'], self.clock() + ttl_s)
        if not await self._wait(self.indicator_visible) or self.leases.get(lease_id) is not row:
            # The client treats this as loss and stops capture; the glyph goes with it.
            self._end(lease_id)
            self._refresh_kind()
            raise IndicatorError('indicator_not_visible')
        return {'ok': True, 'lease_id': lease_id, 'ttl_s': ttl_s}

    def release(self, lease_id):
        require(isinstance(lease_id, str) and LEASE_ID.fullmatch(lease_id))
        if lease_id in self.leases:
            self._end(lease_id)
        self.sweep()
        return {'ok': True}

    def toast(self, slot, text, level, ttl_s):
        require(slot in ('status', 'prompt') and plain_text(text) and level in ('info', 'warning') and strict_int(ttl_s, *TOAST_TTL))
        self._rate('toast', 6, 0.5)
        require(self.publish_toast is not None, 'indicator_unavailable')
        self.publish_toast(slot, text, level, ttl_s)
        return {'ok': True}

    async def set_voice(self, value):
        state, request_id, ttl_s = value['state'], value['request_id'], value['ttl_s']
        level, text = value.get('level'), value.get('text')
        require(state in VOICE_STATES and isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id) and strict_int(ttl_s, *VOICE_TTL))
        require('level' not in value or state == 'listening' and type(level) in (int, float) and math.isfinite(level) and 0 <= level <= 1)
        require('text' not in value or plain_text(text))
        self.sweep()
        now = self.clock()
        if state == 'idle':
            if self.voice is not None and self.voice['request_id'] == request_id:
                self._set_voice(None)
            seq = self.voice_seq
        elif self.voice is not None and (self.voice['state'], self.voice['request_id'], self.voice['text']) == (state, request_id, text):
            # Same state: a level/keep-alive update. No new sequence, no wait; the level is
            # coalesced into the feed at most every LEVEL_INTERVAL_S.
            self.voice['expires'] = now + ttl_s
            if level is not None:
                if now - self.level_at >= LEVEL_INTERVAL_S:
                    self.voice['level'], self.level_pending, self.level_at = float(level), None, now
                else:
                    self.level_pending = float(level)
            return {'ok': True, 'visible': self.voice_visible(self.voice_seq)}
        else:
            self._set_voice({'state': state, 'request_id': request_id, 'text': text,
                             'level': float(level) if level is not None else None, 'expires': now + ttl_s})
            self.level_at = now
            if state == 'wake':
                self.last_wake_utc = int(self.utc())
                self.last_result = None
            elif state in ('answered', 'error'):
                self.last_result = state
            seq = self.voice_seq
        if state != 'idle' and self.asleep():
            # Published (it shows when the screen wakes) but not confirmed visible now.
            return {'ok': True, 'visible': False}
        return {'ok': True, 'visible': await self._wait(lambda: self.voice_visible(seq))}


def reply_line(value):
    raw = json.dumps(value, separators=(',', ':')).encode() + b'\n'
    return raw if len(raw) <= MAX_LINE else b'{"ok":false,"error":"invalid"}\n'


async def answer(indicator, raw):
    """One request line -> one reply line. Never raises."""
    try:
        return reply_line(await indicator.handle(parse_line(raw)))
    except IndicatorError as error:
        return reply_line({'ok': False, 'error': error.code})
    except Exception:
        return reply_line({'ok': False, 'error': 'indicator_unavailable'})


def peer_uid(sock):
    return struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def bind_socket(path, *, group=None, mode=0o660, owner=None):
    """Bind the listener in a trusted directory (owned by this process's user, not writable by
    others). A stale socket from an earlier run of this user is replaced; anything else refuses."""
    path = Path(path)
    owner = os.getuid() if owner is None else owner
    parent = os.lstat(path.parent)
    require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == owner and not parent.st_mode & 0o002, 'indicator_unavailable')
    try:
        old = os.lstat(path)
    except FileNotFoundError:
        old = None
    if old is not None:
        require(stat.S_ISSOCK(old.st_mode) and old.st_uid == owner, 'indicator_unavailable')
        os.unlink(path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
    try:
        sock.bind(str(path))
        if group is not None and os.lstat(path).st_gid != group:
            # The tmpfiles directory is setgid lumenos-wakeword, so the socket inherits it;
            # otherwise this needs membership and fails closed.
            os.chown(path, -1, group)
        os.chmod(path, mode)
        made = os.lstat(path)
        require(stat.S_ISSOCK(made.st_mode) and (group is None or made.st_gid == group) and stat.S_IMODE(made.st_mode) == mode, 'indicator_unavailable')
        sock.listen(16)
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


async def serve(indicator, path, *, allowed_uid, group=None, mode=0o660, deadline_s=2.0):
    """Start the listener; returns the asyncio server. The caller closes it."""
    gate = asyncio.Semaphore(8)

    async def client(reader, writer):
        try:
            sock = writer.get_extra_info('socket')
            if peer_uid(sock) != allowed_uid:
                return              # refused: no reply, nothing read
            async with gate:
                try:
                    raw = await asyncio.wait_for(reader.readline(), deadline_s)
                except (asyncio.TimeoutError, TimeoutError, ValueError, asyncio.LimitOverrunError):
                    raw = b''
                writer.write(await answer(indicator, raw))
                await asyncio.wait_for(writer.drain(), deadline_s)
        except (OSError, asyncio.TimeoutError, TimeoutError):
            pass
        finally:
            writer.close()

    return await asyncio.start_unix_server(client, sock=bind_socket(path, group=group, mode=mode), limit=MAX_LINE)


def toast_publisher(control, validate, *, publisher='wakeword'):
    """Wake-word toasts into the display core's toast lane (same eviction as /v1/notify)."""
    slots = {'status': 'wakeword-status', 'prompt': 'wakeword-prompt'}

    def publish(slot, text, level, ttl_s):
        value = validate({'schema': 1, 'id': slots[slot], 'type': 'notify', 'placement': 'toast', 'ttl_s': ttl_s,
                          'replace': True, 'source': 'Wake word', 'content': {'text': text, 'level': level}})
        control.expire()
        key = (publisher, value['id'])
        control.messages.pop(key, None)
        toasts = [k for k, row in control.messages.items() if row['message']['placement'] == 'toast']
        while len(toasts) >= 3:
            control.messages.pop(toasts.pop(0))
        revision = control.revisions.get(key, 0) + 1
        control.revisions[key] = revision
        control.messages[key] = {'publisher': publisher, 'revision': revision, 'expires': control.clock() + ttl_s, 'message': value}
        control.seq += 1
    return publish
