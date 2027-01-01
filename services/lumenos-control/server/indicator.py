"""Wake-word indicator adapter (services/lumenos-wakeword/INDICATOR-PROTOCOL.md).

The platform-owned microphone glyph and the voice modal. Control publishes both in the kiosk
feed; the renderer ACKs, per surface, what it actually has on glass over the kiosk principal
(contract section 7). A lease or a voice state is confirmed to the wake-word daemon only while the
display is trusted, fresh and known awake AND a fresh ACK shows the current sequence; leases are
granted for a few seconds and revoked as soon as either goes away.

Two halves:
- Indicator: transport-neutral state (leases, voice state, renderer ACK). Injected clock.
- serve(): the AF_UNIX listener /run/lumenos-indicator/wakeword.sock, SO_PEERCRED uid ==
  lumenos-wakeword. One JSON line in, one out, each <= 4096 bytes. Not the kiosk socket,
  never on the network, not owner authority and not a cards:write grant.
"""
import asyncio
import collections
import importlib.util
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
SURFACES = ('shown', 'cleared', 'hidden')     # per-surface renderer ACK (contract 7.1)
ACK_FRESH_S = 2.0           # a lease/voice confirmation needs a renderer ACK at most this old
CARD_WAIT_S = 3
CARD_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
GENERATION = re.compile(r'[0-9a-f]{32}')
ACK_WAIT_S = 1.5            # how long a lease or a voice change waits for the renderer to ACK it
RENEW_WAIT_S = 1.0          # how long a renew waits (the client renews every grant/3 = 1.33 s)
LEASE_GRANT_S = 4           # granted lease lifetime: short, so capture is bound to renderer liveness
CAPTURE_STOP_GRACE_S = 3.5  # client capture stop: SIGTERM, 1 s, SIGKILL, 2 s (+ margin)
SWEEP_S = 0.25              # revocation/expiry sweep cadence of the adapter task
LEVEL_INTERVAL_S = 0.1      # level updates are coalesced to at most 10 per second in the feed
MAX_LEASES = 4
LEASE_TTL = (5, 120)        # requested; the grant is min(requested, LEASE_GRANT_S)
VOICE_TTL = (1, 90)
TOAST_TTL = (5, 30)
TEXT_MAX = 200
RETIRED_MAX = 64
RANK = {'wake': 0, 'listening': 1, 'thinking': 2, 'answered': 3, 'error': 3}
REQUEST_ID = re.compile(r'[0-9a-f]{16}\Z')
LEASE_ID = re.compile(r'[A-Za-z0-9_-]{1,64}\Z')
UI_STATE = Path('/run/lumenos/ui/state.json')
UI_STATE_FRESH_S = 10.0     # lumenos-ui-state rewrites it every 2 s
UI_STATE_FUTURE_S = 2.0
UI_OBS_MAX_MS = 5000  # copied source must be fresh at observation; observation fresh at consumer
AWAKE_CACHE_S = 0.5
AWAKE_MODES = ('full', 'quiet')
# The shared dim policy's names for an owner wake (lumenos-dim.py OWNER_WAKE_REASONS): the screen is
# lit inside the face Sleep window because the owner's own camera view is showing its sign.
OWNER_WAKE_REASONS = ('camera-view',)
_face_spec = importlib.util.spec_from_file_location('indicator_face_schema', Path(__file__).with_name('face_sleep.py'))
_FACE = importlib.util.module_from_spec(_face_spec)
_face_spec.loader.exec_module(_FACE)
_native_spec = importlib.util.spec_from_file_location('indicator_native_ownership', Path(__file__).with_name('native_ownership.py'))
_NATIVE = importlib.util.module_from_spec(_native_spec)
_native_spec.loader.exec_module(_NATIVE)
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


def read_ui_state(path=UI_STATE, *, owners=None):
    """The shared UI state record, or None unless it is a trusted file: regular, no symlink,
    owner in `owners`, not group/world writable, 1..16384 bytes, one JSON object."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 16384 or info.st_mode & 0o022:
            return None
        if owners is not None and info.st_uid not in owners:
            return None
        value = json.loads(os.read(fd, 16385), object_pairs_hook=_pairs, parse_constant=_constant)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, UnicodeError, RecursionError, IndicatorError):
        return None
    finally:
        os.close(fd)


def known_awake(value, utc_now, *, monotonic=None, boot_id=None, owner_wake=False):
    """Microphone consent rule (contract 7.2): the record is wall-clock fresh and says the shared
    lumenos-dim policy (the one the root dimmer runs) has the panel lit. The display's own
    fail-awake rule (no policy, no presence feed) is availability, not consent: it is NOT awake
    here unless the shared policy produced it.

    owner_wake=True (the owner camera view only) also accepts a face Sleep `off` frame, and only
    when that same record says the shared policy lit the panel at full for a named owner wake.
    Control never assumes it: the policy process read control's wake feed and decided. Without
    the flag the answer in the Sleep window is False as before, so the microphone, voice and
    apps are not given a lit screen by someone looking in."""
    if not isinstance(value, dict):
        return False
    ts = value.get('ts')
    if type(ts) not in (int, float) or not math.isfinite(ts) or not -UI_STATE_FUTURE_S <= utc_now - ts <= UI_STATE_FRESH_S:
        return False
    if not (value.get('awake') is True and value.get('policyStatus') == 'shared-policy'
            and value.get('backlightMode') in AWAKE_MODES
            and type(value.get('policy_api')) is int and value['policy_api'] == 2):
        return False
    try:
        if boot_id is None:
            boot_id = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        monotonic = time.monotonic() if monotonic is None else monotonic
        mono_ms = math.floor(monotonic * 1000)
        stamp = value.get('mono_ms')
        if value.get('boot_id') != boot_id or type(stamp) is not int or not 0 <= mono_ms - stamp <= UI_OBS_MAX_MS:
            return False
        face = value.get('faceSleep')
        if not isinstance(face, dict) or face.get('status') != 'fresh':
            return False
        frame = _FACE.validate(face.get('frame'))
        if not (frame['boot_id'] == boot_id and 0 <= stamp - frame['mono_ms'] <= _FACE.MAX_AGE_MS
                and face.get('mode') == frame['mode'] and face.get('why') == frame['why']):
            return False
        if frame['mode'] in ('pass', 'full'):
            return True
        return (owner_wake is True and frame['mode'] == 'off' and value.get('backlightMode') == 'full'
                and isinstance(face.get('ownerWake'), str) and face['ownerWake'] in OWNER_WAKE_REASONS)
    except (OSError, ValueError, TypeError, OverflowError):
        return False


def display_awake(path=UI_STATE, *, owners=None, utc=time.time):
    """One stateless read: True only for a trusted, fresh, known-awake record."""
    return known_awake(read_ui_state(path, owners=owners), utc())


def display_asleep(path=UI_STATE, *, owners=None, utc=time.time):
    """Asleep OR unknown. Missing, stale, untrusted or fail-awake state counts as asleep here
    (fail closed for the microphone)."""
    return not display_awake(path, owners=owners, utc=utc)


class DisplayState:
    """Callable awake check for the adapter: display_awake() plus a monotonic liveness rule
    (the record's ts must have changed within UI_STATE_FRESH_S of control's monotonic clock, so a
    frozen writer stays stale across a wall-clock step), cached for AWAKE_CACHE_S.
    owner_wake() is the same read with known_awake(owner_wake=True): for the owner camera view."""

    def __init__(self, path=UI_STATE, *, owners=None, utc=time.time, clock=time.monotonic):
        self.path, self.owners, self.utc, self.clock = path, owners, utc, clock
        self.last_ts = None
        self.changed_at = None
        self.cached_at = -math.inf
        self.cached = self.cached_owner_wake = False
        self.quiet = True

    def __call__(self):
        self._read()
        return self.cached

    def owner_wake(self):
        self._read()
        return self.cached_owner_wake

    def _read(self):
        now = self.clock()
        if 0 <= now - self.cached_at < AWAKE_CACHE_S:
            return
        value = read_ui_state(self.path, owners=self.owners)
        # A new observation may be published during the read. Comparing it with the
        # pre-IO clock would spuriously classify a legitimate writer as future-dated.
        now = self.clock()
        ts = value.get('ts') if isinstance(value, dict) else None
        if ts is not None and ts != self.last_ts:
            self.last_ts, self.changed_at = ts, now
        alive = self.changed_at is not None and 0 <= now - self.changed_at <= UI_STATE_FRESH_S
        utc = self.utc()
        self.cached = bool(alive and known_awake(value, utc, monotonic=now))
        self.cached_owner_wake = bool(alive and known_awake(value, utc, monotonic=now, owner_wake=True))
        self.cached_at = now
        self.quiet = not (self.cached and value.get('quiet') is False and value.get('backlightMode') == 'full')


BACKLIGHT_STATE = Path('/run/lumenos/backlight.json')
BACKLIGHT_STATE_MAX_AGE_MS = 3000
BACKLIGHT_STATE_FIELDS = frozenset({'schema', 'boot_id', 'generation', 'seq', 'mono_ms', 'valid_for_ms',
                                    'mode', 'power', 'brightness', 'level', 'max_brightness', 'lit'})
PANEL_CACHE_S = 0.1


def panel_lit(value, *, monotonic, boot_id):
    """The root dimmer's read-back record says the panel is lit at full NOW: exact fields, this
    boot, 0..3000 ms old by the writer's monotonic stamp, power positively read as on ('absent'
    and 'unknown' never count), brightness read back equal to the full level it meant to set, and not zero. This is
    applied evidence; the UI-state record (known_awake) is only the policy's intent."""
    if not isinstance(value, dict) or set(value) != BACKLIGHT_STATE_FIELDS:
        return False
    ints = (('schema', 1, 1), ('seq', 1, 2 ** 53 - 1), ('mono_ms', 0, 2 ** 53 - 1), ('valid_for_ms', BACKLIGHT_STATE_MAX_AGE_MS, BACKLIGHT_STATE_MAX_AGE_MS),
            ('brightness', 1, 2 ** 31), ('level', 1, 2 ** 31), ('max_brightness', 1, 2 ** 31))
    if not all(type(value[k]) is int and low <= value[k] <= high for k, low, high in ints):
        return False
    if not (isinstance(value['generation'], str) and re.fullmatch('[0-9a-f]{32}', value['generation'])
            and isinstance(boot_id, str) and value['boot_id'] == boot_id):
        return False
    if not 0 <= math.floor(monotonic * 1000) - value['mono_ms'] <= BACKLIGHT_STATE_MAX_AGE_MS:
        return False
    return (value['lit'] is True and value['mode'] == 'full' and value['power'] == 'on'
            and value['brightness'] == value['level'] <= value['max_brightness'])


class PanelState:
    """Callable: True only while the root dimmer's own record proves the panel lit at full.
    The file must be root's, single-link, not group/world writable, under directories only root
    can write (face_sleep.trusted_read): neither this process nor the UI user can make one.
    Missing, stale, unreadable or odd means not lit. Cached for PANEL_CACHE_S."""

    def __init__(self, path=BACKLIGHT_STATE, *, owners=frozenset({0}), trust_root=Path('/'), clock=time.monotonic, boot_id=None):
        self.path, self.owners, self.trust_root, self.clock = Path(path), frozenset(owners), Path(trust_root), clock
        self.boot_id = boot_id
        self.cached_at, self.cached = -math.inf, False

    def read(self):
        try:
            raw = _FACE.trusted_read(self.path, trust_root=self.trust_root, owners=self.owners, limit=1024)
            value = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)
            if self.boot_id is None:
                self.boot_id = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
            return value
        except (OSError, ValueError, UnicodeError, RecursionError, IndicatorError):
            return None

    def __call__(self):
        now = self.clock()
        if 0 <= now - self.cached_at < PANEL_CACHE_S:
            return self.cached
        value = self.read()
        now = self.clock()  # the record may have been published during the read
        self.cached, self.cached_at = bool(value is not None and panel_lit(value, monotonic=now, boot_id=self.boot_id)), now
        return self.cached


def _never_awake():
    return False


class Indicator:
    """Lease/voice/ACK state. Sequences start from a per-process random base so an ACK from a
    renderer that saw a previous daemon can never confirm this one's state.

    awake: callable, True only when the display is trusted, fresh and known awake (DisplayState
    in production). Default: never awake (fail closed). `asleep` is accepted as its negation.
    lit(owner_wake=True) asks awake.owner_wake() instead when `awake` has one (DisplayState):
    also True while the panel is lit by an owner wake inside the face Sleep window. Only the
    owner camera view calls it that way; an `awake` without it means the plain rule."""

    def __init__(self, *, clock=time.monotonic, utc=time.time, awake=None, asleep=None, toast=None,
                 generation=None, boot=None, native_enabled=False):
        self.clock = clock
        self.utc = utc
        if awake is None:
            awake = (lambda: not asleep()) if asleep is not None else _never_awake
        self.awake = awake
        self.publish_toast = toast
        self.indicator_seq = secrets.randbelow(2 ** 31)
        self.voice_seq = secrets.randbelow(2 ** 31)
        self.kind = None
        self.leases = {}                # id -> {'kind','created','expires','hold','confirmed','revoked'}
        self.ended = {}                 # recently gone lease ids -> True (lease_expired)
        self.voice = None               # {'state','request_id','text','level','expires'}
        self.retired = collections.deque(maxlen=RETIRED_MAX)
        self.level_pending = None
        self.level_at = -math.inf
        self.ack = None                 # {'indicator_seq','voice_seq','indicator','voice','at'}
        self.shown_at = -math.inf       # last ACK showing the glyph of the then-current seq
        self.last_wake_utc = None
        self.last_result = None
        self.revocations = 0
        self.buckets = {}
        self.ack_wait_s = ACK_WAIT_S
        self.renew_wait_s = RENEW_WAIT_S
        self._event = None
        if boot is None:
            try:
                boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
            except OSError:
                boot = None  # Legacy software indication works; native takeover stays unavailable.
        self.native = _NATIVE.NativeOwnership(boot=boot, generation=generation or secrets.token_hex(16), clock=clock,
                                               enabled=native_enabled)
        self.native.set_indicator(self.indicator_seq, 'none')

    # ---- state ----
    def _refresh_kind(self):
        kinds = {row['kind'] for row in self.leases.values()}
        kind = 'mic-recording' if 'mic-recording' in kinds else 'mic-listening' if kinds else None
        if kind != self.kind:
            self.kind = kind
            self.indicator_seq += 1
            self.native.set_indicator(self.indicator_seq, kind or 'none')

    def _end(self, lease_id):
        self.leases.pop(lease_id, None)
        self.ended[lease_id] = True
        while len(self.ended) > 64:
            self.ended.pop(next(iter(self.ended)))

    def _fresh(self):
        return self.ack is not None and 0 <= self.clock() - self.ack['at'] <= ACK_FRESH_S

    def _revoke(self, rows, reason):
        for row in rows:
            row['revoked'] = True
        if rows:
            self.revocations += 1

    def _retire(self):
        if self.voice is not None:
            self.retired.append(self.voice['request_id'])

    def sweep(self):
        now = self.clock()
        for lease_id, row in list(self.leases.items()):
            if row['hold'] <= now:
                # Grant expiry plus the client's capture-stop grace: only now may the glyph go.
                self._end(lease_id)
        live = [row for row in self.leases.values() if not row['revoked'] and row['expires'] > now]
        if self.native.tick():
            # Proof loss and the fenced stop effect are one state step. The custody actor
            # dispatches effects outside this object; it cannot renew any revoked grant.
            self._revoke(live, 'native_proof_lost')
            live = []
        if live or self.voice is not None:
            awake = self.awake()
            if not awake:
                self.native.stop('display_not_awake')
                # Asleep or unknown: no protected glyph can be seen, so no microphone lease.
                self._revoke(live, 'asleep')
                live = []
                if self.voice is not None:
                    if self.voice['state'] in ('wake', 'listening', 'thinking'):
                        self.last_result = 'expired'
                    self._retire()
                    self._set_voice(None)
            if live and self.native.phase == 'software' and self._fresh() and self.ack['indicator'] == 'hidden':
                # The renderer says the glyph is not on glass: revoke every lease it saw.
                self._revoke([row for row in live if row['created'] <= self.ack['at']], 'hidden')
            confirmed = [row for row in live if row['confirmed'] and not row['revoked']]
            if confirmed and self.native.phase == 'software' and now - self.shown_at > ACK_FRESH_S:
                # No fresh ACK showing the glyph: the renderer stalled, died or lost the page.
                self._revoke(confirmed, 'stale')
        self._refresh_kind()
        if self.voice is not None and self.voice['expires'] <= now:
            # Dead-man: the daemon stopped updating, so the modal goes away.
            if self.voice['state'] in ('wake', 'listening', 'thinking'):
                self.last_result = 'expired'
            self._retire()
            self._set_voice(None)
        if self.level_pending is not None and now - self.level_at >= LEVEL_INTERVAL_S and self.voice is not None:
            self.voice['level'] = self.level_pending
            self.level_pending = None
            self.level_at = now

    def _set_voice(self, value):
        if value is not None and value['state'] != 'answered':
            self.native.stop('protected_voice')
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
        authorized=self.indicator_visible()and any(row['confirmed']and not row['revoked']and row['expires']>self.clock()for row in self.leases.values())
        return {'indicator': self.kind, 'capture_authorized':authorized, 'display_awake':bool(self.awake()), 'voice': self.voice['state'] if self.voice else 'idle',
                'renderer_ack_fresh': self._fresh(), 'last_wake_utc': self.last_wake_utc, 'last_result': self.last_result,
                'display_owner': self.native.snapshot()}

    # ---- renderer ACK ----
    def acknowledge(self, indicator_seq, voice_seq, indicator, voice, card=None, epoch=None):
        """What the renderer has on glass now, per surface (contract 7.1). `card` is the
        foreground card the renderer painted: {publisher, id, revision, generation, state:
        shown|cleared}; generation is the display frame's (random per control process), so a
        receipt from an earlier process can never match a card revision reused after restart.
        The card may also carry `stage` (boolean): true only while the page has the full-screen
        stage layer for that card painted. It is required for an app's stage card and ignored
        for every other card."""
        require(strict_int(indicator_seq, 0, 2 ** 53) and strict_int(voice_seq, 0, 2 ** 53)
                and isinstance(indicator, str) and indicator in SURFACES and isinstance(voice, str) and voice in SURFACES)
        require(card is None or (isinstance(card, dict) and set(card) - {'stage'} == {'publisher', 'id', 'revision', 'generation', 'state'}
                                 and type(card.get('stage', False)) is bool
                                 and all(isinstance(card[k], str) and CARD_ID.fullmatch(card[k]) for k in ('publisher', 'id'))
                                 and isinstance(card['generation'], str) and GENERATION.fullmatch(card['generation']) is not None
                                 and strict_int(card['revision'], 1, 2 ** 53) and card['state'] in ('shown', 'cleared')))
        require(epoch is None or (isinstance(epoch, str) and GENERATION.fullmatch(epoch) is not None))
        now = self.clock()
        self.ack = {'indicator_seq': indicator_seq, 'voice_seq': voice_seq, 'indicator': indicator, 'voice': voice, 'at': now,
                    'card': {k: v for k, v in card.items() if k != 'stage'} if card else None,
                    'card_stage': bool(card and card.get('stage', False))}
        if indicator == 'shown' and indicator_seq == self.indicator_seq and self.kind is not None:
            self.shown_at = now
        self.sweep()
        # Expiry may change either surface. An ACK for the pre-sweep state cannot
        # complete the native restoration barrier, even if its epoch matches.
        applied = (indicator_seq == self.indicator_seq and voice_seq == self.voice_seq
                   and indicator == ('shown' if self.kind is not None else 'cleared')
                   and voice == ('cleared' if self.voice is None or self.voice['state'] == 'answered' else 'shown'))
        self.native.observe_dom(epoch, applied=applied)
        self.sweep()
        if self._event is not None:
            self._event.set()
            self._event = None

    def _indicator_applied(self):
        """The fresh ACK shows exactly the current indicator state (glyph, or no glyph)."""
        if self.native.phase != 'software':
            return self.native.visible()
        return (self._fresh() and self.ack['indicator_seq'] == self.indicator_seq
                and self.ack['indicator'] == ('shown' if self.kind is not None else 'cleared'))

    def lit(self, owner_wake=False):
        """The display is known awake; with owner_wake, also when it is lit by an owner wake."""
        wake = getattr(self.awake, 'owner_wake', None) if owner_wake else None
        return bool(wake() if callable(wake) else self.awake())

    def card_visible(self, publisher, card_id, revision, generation, stage=False, owner_wake=False):
        """A fresh ACK (at most ACK_FRESH_S old) shows exactly this card revision of this display
        generation on glass, and the display is known awake. stage: the same ACK must also say the
        page's full-screen stage layer for that card is painted (a page without that layer shows
        only the text card and never says so). owner_wake: see lit()."""
        self.sweep()
        if self.native.phase != 'software':
            return False
        card = self.ack.get('card') if self._fresh() else None
        return (self.lit(owner_wake) and card == {'publisher': publisher, 'id': card_id, 'revision': revision,
                                                'generation': generation, 'state': 'shown'}
                and (not stage or self.ack.get('card_stage') is True))

    async def wait_card(self, publisher, card_id, revision, generation, timeout=CARD_WAIT_S, stage=False, owner_wake=False):
        return await self._wait(lambda: self.card_visible(publisher, card_id, revision, generation, stage, owner_wake), timeout)

    def indicator_visible(self):
        self.sweep()
        return self.kind is not None and self.awake() and self._indicator_applied()

    def voice_visible(self, seq):
        """Every positive voice reply: known awake, a fresh ACK of this exact voice seq showing the
        modal (wake/listening/thinking/error) or the cleared state (idle/answered), and the
        current indicator state applied."""
        self.sweep()
        if self.native.phase != 'software' or seq != self.voice_seq or not self.awake() or not self._indicator_applied():
            return False
        want = 'cleared' if self.voice is None or self.voice['state'] == 'answered' else 'shown'
        return self.ack['voice_seq'] == seq and self.ack['voice'] == want

    def begin_native(self, run, instance, *, protected=False):
        """Internal custody entry only. A serialized app request cannot invoke this method."""
        self.sweep()
        require(self.awake() and not protected and (self.voice is None or self.voice['state'] == 'answered'), 'native_surface_protected')
        binding = {'boot': self.native.boot, 'control_generation': self.native.generation,
                   'own_epoch': secrets.token_hex(16), 'run': run, 'instance': instance}
        try:
            held = self.native.begin(binding)
        except _NATIVE.OwnershipError as exc:
            raise IndicatorError(str(exc)) from None
        self.ack = None
        return {'binding': binding, **held}

    def require_native_reconciliation(self):
        self.native.require_reconciliation()
        self.ack = None
        self.sweep()
        self._notify()

    def reconcile_native(self, proof):
        try:
            accepted = self.native.reconcile_software(proof)
        except _NATIVE.OwnershipError as exc:
            raise IndicatorError(str(exc)) from None
        self.ack = None
        self.sweep()
        self._notify()
        return accepted

    def native_receipt(self, binding, receipt):
        applied = self.native.receipt(binding, receipt)
        if applied and self.kind is not None:
            self.shown_at = receipt['pts_ns'] / 1_000_000_000
        self.sweep()
        self._notify()
        return applied

    def native_retired(self, binding, **proof):
        try:
            accepted = self.native.retired(binding, **proof)
        except _NATIVE.OwnershipError as exc:
            raise IndicatorError(str(exc)) from None
        if accepted:
            self.ack = None
        self.sweep()
        self._notify()
        return accepted

    def _notify(self):
        if self._event is not None:
            self._event.set()
            self._event = None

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

    async def lease(self, kind, ttl_s):
        require(kind in KINDS and strict_int(ttl_s, *LEASE_TTL))
        self.sweep()
        require(len(self.leases) < MAX_LEASES, 'indicator_unavailable')
        # Both kinds: no trusted, fresh, known-awake display means no visible glyph, so no lease.
        # Nothing is published for a refused request.
        require(self.awake(), 'indicator_not_visible')
        grant = min(ttl_s, LEASE_GRANT_S)
        now = self.clock()
        lease_id = secrets.token_urlsafe(24)
        row = {'kind': kind, 'created': now, 'expires': now + grant, 'hold': now + grant + CAPTURE_STOP_GRACE_S,
               'confirmed': False, 'revoked': False}
        self.leases[lease_id] = row
        self._refresh_kind()
        if not await self._wait(lambda: self.leases.get(lease_id) is row and not row['revoked'] and self.indicator_visible()):
            # Never confirmed, so the client never opened the microphone: the glyph can go now.
            self.leases.pop(lease_id, None)
            self._refresh_kind()
            raise IndicatorError('indicator_not_visible')
        row['confirmed'] = True
        return {'ok': True, 'lease_id': lease_id, 'ttl_s': grant}

    async def renew(self, lease_id, ttl_s):
        require(isinstance(lease_id, str) and LEASE_ID.fullmatch(lease_id) and strict_int(ttl_s, *LEASE_TTL))
        self.sweep()
        row = self.leases.get(lease_id)
        require(row is not None, 'lease_expired' if lease_id in self.ended else 'lease_unknown')
        require(row['expires'] > self.clock(), 'lease_expired')
        require(not row['revoked'], 'indicator_not_visible')
        grant = min(ttl_s, LEASE_GRANT_S)
        if not await self._wait(lambda: self.leases.get(lease_id) is row and not row['revoked'] and self.indicator_visible(),
                                self.renew_wait_s):
            # The client treats this as loss and stops capture. The glyph stays until the old
            # grant plus the capture-stop grace has passed (sweep), never shorter.
            if self.leases.get(lease_id) is row:
                self._revoke([row], 'renew')
            raise IndicatorError('indicator_not_visible')
        now = self.clock()
        row['expires'] = now + grant
        row['hold'] = now + grant + CAPTURE_STOP_GRACE_S
        return {'ok': True, 'lease_id': lease_id, 'ttl_s': grant}

    def release(self, lease_id):
        require(isinstance(lease_id, str) and LEASE_ID.fullmatch(lease_id))
        if lease_id in self.leases:
            # The client releases only after its capture stopped: the glyph may go at once.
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
        current = self.voice
        if state == 'idle':
            if current is None or current['request_id'] != request_id:
                return {'ok': True, 'visible': False}        # nothing of this request is shown: no-op
            self._retire()
            self._set_voice(None)
            seq = self.voice_seq
            return {'ok': True, 'visible': await self._wait(lambda: self.voice_visible(seq))}
        if current is None or current['request_id'] != request_id:
            # Only a wake admits a request, and only a new one. Anything else is an older (or
            # superseded) request's late message: it must not replace or close the current one.
            require(state == 'wake' and request_id not in self.retired, 'stale_request')
            require(self.awake(), 'indicator_not_visible')
            self._retire()
            self._set_voice({'state': 'wake', 'request_id': request_id, 'text': text, 'level': None, 'expires': now + ttl_s})
            self.level_at = now
            self.last_wake_utc = int(self.utc())
            self.last_result = None
            seq = self.voice_seq
            return {'ok': True, 'visible': await self._wait(lambda: self.voice_visible(seq))}
        if (current['state'], current['text']) == (state, text):
            # Same state: a level/keep-alive update. No new sequence and no wait, but the same
            # visibility predicate as a change: never an early visible:true.
            current['expires'] = now + ttl_s
            if level is not None:
                if now - self.level_at >= LEVEL_INTERVAL_S:
                    current['level'], self.level_pending, self.level_at = float(level), None, now
                else:
                    self.level_pending = float(level)
            return {'ok': True, 'visible': self.voice_visible(self.voice_seq)}
        # Within one request states only move forward, and a final state is final.
        require(RANK[state] >= RANK[current['state']] and RANK[current['state']] < 3, 'stale_request')
        self._set_voice({'state': state, 'request_id': request_id, 'text': text,
                         'level': float(level) if level is not None else None, 'expires': now + ttl_s})
        self.level_at = now
        if state in ('answered', 'error'):
            self.last_result = state
        seq = self.voice_seq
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

    server = await asyncio.start_unix_server(client, sock=bind_socket(path, group=group, mode=mode), limit=MAX_LINE)

    async def sweeper():
        # Revocation does not wait for traffic: display asleep, a hidden ACK or a stalled renderer
        # is acted on within SWEEP_S even when nobody polls or renews.
        while server.is_serving():
            try:
                indicator.sweep()
            except Exception:       # noqa: BLE001 - the sweep must never stop the adapter
                pass
            await asyncio.sleep(SWEEP_S)
    server.lumenos_sweeper = asyncio.ensure_future(sweeper())
    return server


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
