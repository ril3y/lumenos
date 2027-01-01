#!/usr/bin/env python3
"""lumenos-dim — turn the Mirror backlight OFF when there is no motion/presence,
and back ON (full) on motion. Optionally dims briefly as an "about to sleep" cue
in the last seconds before switching off. Reduces LCD image persistence, power
and heat.

OFF is a real power-off: brightness 0 AND bl_power = FB_BLANK_POWERDOWN (4), so
the backlight is actually cut, not just set to minimum duty.

Presence contract:
  PRESENCE_FILE holds the epoch seconds (float) of the LAST detected motion,
  written atomically by ANY source — lumenos-presence-cam (provisional), the
  future lumenos-gesture service, a PIR, or `date +%s > PRESENCE_FILE`.

Fail-safe:
  - PRESENCE_FILE missing/unreadable => no source => stay FULL (never leave the
    panel dark because a feeder died or was never started).
  - SIGTERM/SIGINT => power on + restore FULL, then exit.
"""
import os
import sys
import time
import signal
import math
import datetime
import json
import pwd
import re
import stat

FB_BLANK_UNBLANK = "0"
FB_BLANK_POWERDOWN = "4"
POLICY_API = 2  # face-aware intent; old cached API1 modules never qualify microphone consent
FACE_OFF_GRACE_S = 9.0  # awake cache + sweep + last lease grant + capture TERM/KILL/reap (8.25s)

DEFAULTS = {
    "BACKLIGHT_PATH": "auto",                 # "auto" = first /sys/class/backlight/*
    "PRESENCE_FILE": "/run/lumenos/presence",
    "FULL_PCT": "100",
    "PREDIM_PCT": "12",                       # brightness during the pre-off dim cue
    "QUIET_PCT": "5",                         # the one quiet level: night clock, dark room, short idle
    "QUIET_IDLE": "0",                        # seconds of no motion -> quiet level (0 = no idle quiet step)
    "AMBIENT_FILE": "/run/lumenos/ambient-dark",  # 1 = room dark, 0 = lit; written by the presence feeder
    "IDLE_TIMEOUT": "60",                     # seconds of no motion -> backlight OFF
    "PREDIM_LEAD": "10",                      # dim cue starts this many s BEFORE off (0 = no cue)
    "RAMP_MS": "600",
    "POLL_MS": "500",
    "SOURCE_HEARTBEAT_FILE": "/run/lumenos/presence-health",
    "SOURCE_MAX_AGE": "5",
    "SETTINGS_FILE": "/etc/lumenos/settings.json",
    "MANUAL_WAKE_FILE": "/run/lumenos/manual-wake.json",
    "MANUAL_WAKE_HOLD_SEC": "30",
    # Face Sleep time power feed published by lumenos-control (server/README.md "Face schedule
    # and backlight"). Missing/stale/invalid = pass to the policy below, never forced dark/bright.
    "FACE_SLEEP_FILE": "/run/lumenos-control/face-sleep.json",
    "FACE_SLEEP_OWNER": "lumenos-control",
    # Owner "Look in" wake feed, same writer, directory and trust rules as the face Sleep feed.
    # Fresh + view:true = screen on at full so the "Camera is being viewed" sign is visible.
    "CAMERA_VIEW_FILE": "/run/lumenos-control/camera-view.json",
    "UI_STATE_FILE": "/run/lumenos/ui/state.json",
    "UI_STATE_OWNER": "mirror",
    # What this root process READ BACK from the backlight after applying the policy, each poll.
    # /run/lumenos is root-owned 0755: the UI and control users can read it and cannot write it.
    "BACKLIGHT_STATE_FILE": "/run/lumenos/backlight.json",
}


def load_conf(path):
    cfg = dict(DEFAULTS)
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.split("#", 1)[0].strip()   # tolerate inline comments
    except FileNotFoundError:
        pass
    for k in list(cfg):                        # env overrides conf
        if k in os.environ:
            cfg[k] = os.environ[k]
    for key in ('FULL_PCT','PREDIM_PCT','QUIET_PCT','QUIET_IDLE','IDLE_TIMEOUT','PREDIM_LEAD','RAMP_MS','POLL_MS','SOURCE_MAX_AGE','MANUAL_WAKE_HOLD_SEC'):
        value=float(cfg[key])
        if not math.isfinite(value) or value<0:
            raise ValueError('invalid dim configuration: '+key)
    if not 0<float(cfg['FULL_PCT'])<=100 or max(float(cfg['PREDIM_PCT']),float(cfg['QUIET_PCT']))>float(cfg['FULL_PCT']) or float(cfg['QUIET_PCT'])<=0:
        raise ValueError('invalid dim brightness bounds')
    if min(float(cfg[k])for k in ('IDLE_TIMEOUT','POLL_MS','SOURCE_MAX_AGE'))<=0:
        raise ValueError('dim timeout/poll bounds must be positive')
    return cfg


def read_json_file(path, limit=16384, root_only=False):
    """Bounded regular-file read; a bad/stale settings source never hangs polling."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('not a bounded regular JSON file')
        if root_only and (info.st_uid != 0 or info.st_mode & 0o022):
            raise ValueError('manual wake must be root-owned and not writable by others')
        data = os.read(fd, limit + 1)
        if len(data) > limit:
            raise ValueError('JSON file too large')
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError('JSON object required')
        return value
    finally:
        os.close(fd)


def load_settings(path):
    """Settings are re-read each poll, so changes take effect without a restart."""
    try:
        return read_json_file(path)
    except (OSError, ValueError, UnicodeError):
        return {}


def quiet_window(settings, local_now):
    """Return this active local-time window's start, else None. [start,end).

    Equal endpoints disable the window. Missing/malformed configuration keeps the
    normal presence fail-safe. Local civil time intentionally follows system TZ/DST.
    """
    quiet = settings.get('quietHours')
    if not isinstance(quiet, dict) or quiet.get('enabled') is not True:
        return None
    def minute(value):
        if not isinstance(value, str) or len(value) != 5 or value[2] != ':':
            raise ValueError('invalid quiet-hours time')
        h, m = value[:2], value[3:]
        if not h.isascii() or not m.isascii() or not h.isdecimal() or not m.isdecimal():
            raise ValueError('invalid quiet-hours time')
        h, m = int(h), int(m)
        if h > 23 or m > 59:
            raise ValueError('invalid quiet-hours time')
        return h * 60 + m
    try:
        start, end = minute(quiet.get('start')), minute(quiet.get('end'))
    except ValueError:
        return None
    current = local_now.hour * 60 + local_now.minute
    if start == end:
        return None
    if start < end:
        if not start <= current < end:
            return None
        day = local_now.date()
    else:
        if end <= current < start:
            return None
        day = local_now.date() - datetime.timedelta(days=current < end)
    return datetime.datetime.combine(day, datetime.time(start // 60, start % 60))


def manual_wake_active(cfg, window_start, now, monotonic):
    """Reserved trusted touch/tap bridge input; presence/gesture never creates it.

    There is no producer shipped/enabled yet. An eventual privileged local input
    bridge must bind events to this boot; arbitrary browser prefs cannot wake it.
    """
    try:
        event = read_json_file(cfg['MANUAL_WAKE_FILE'], root_only=True)
        with open('/proc/sys/kernel/random/boot_id') as f:
            boot_id = f.read().strip()
        if event.get('boot_id') != boot_id or event.get('type') not in ('tap', 'touch'):
            return False
        wall, mono = event['ts'], event['ts_mono']
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in (wall, mono)):
            return False
        age = monotonic - mono
        return (window_start.timestamp() <= wall <= now and
                0 <= now - wall <= float(cfg['MANUAL_WAKE_HOLD_SEC']) and
                0 <= age < float(cfg['MANUAL_WAKE_HOLD_SEC']))
    except (OSError, ValueError, UnicodeError, KeyError, TypeError, OverflowError):
        return False


def quiet_reason(cfg, settings, state, window):
    """Why the display is quiet now, else None. Every dimming cause goes through here.

    'hours' = inside the quietHours clock window; 'dark' = the feeder reports a dark room;
    'idle' = no motion for quietIdleSec. All three give the same QUIET_PCT level. Dark and
    idle need a live feeder, so a dead one still fails to full outside quiet hours.
    """
    if window is not None:
        return 'hours'
    if state['status'] != 'fresh':
        return None
    if settings.get('quietWhenDark') is not False:
        try:
            if read_scalar(cfg['AMBIENT_FILE']) == 1:
                return 'dark'
        except (OSError, ValueError):
            pass
    idle = settings.get('quietIdleSec')
    if not (type(idle) in (int, float) and math.isfinite(idle) and 0 <= idle <= 86400):
        idle = float(cfg['QUIET_IDLE'])
    return 'idle' if idle > 0 and state['presenceAge'] >= idle else None


# ---------------------------------------------------------------- face Sleep time feed
# Schema 1, shared fixtures in tests/fixtures/face-sleep/. During an ACTIVE face Sleep window this
# decision wins over quietHours/nightClock/manual wake/dark/idle; outside it, mode is 'pass' and
# the policy above is unchanged. Freshness is the producer's kernel-monotonic stamp, so a repeated
# file can never extend itself; backwards seq, a changed body at the same seq or a retired
# generation is refused.
FACE_SLEEP_MAX_AGE_MS = 3000
UI_OBS_MAX_MS = 5000  # 2s UI period + compute/publication/scheduling margin, not source freshness
FACE_SLEEP_FIELDS = frozenset({'schema', 'boot_id', 'generation', 'seq', 'mono_ms', 'valid_for_ms',
                               'active', 'asleep', 'page', 'why', 'wake', 'mode'})
_BOOT_RE = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_GEN_RE = re.compile(r'[0-9a-f]{32}')
_PAGE_RE = re.compile(r'[a-z][a-z0-9-]{0,23}')


def face_sleep_valid(value):
    """Exact schema-1 shape and consistency (mirrors control face_sleep.validate)."""
    if not isinstance(value, dict) or set(value) != FACE_SLEEP_FIELDS:
        return False
    ints = (('schema', 1, 1), ('seq', 1, 2**53 - 1), ('mono_ms', 0, 2**53 - 1),
            ('valid_for_ms', FACE_SLEEP_MAX_AGE_MS, FACE_SLEEP_MAX_AGE_MS))
    if not all(type(value[k]) is int and lo <= value[k] <= hi for k, lo, hi in ints):
        return False
    if not (isinstance(value['boot_id'], str) and _BOOT_RE.fullmatch(value['boot_id'])
            and isinstance(value['generation'], str) and _GEN_RE.fullmatch(value['generation'])
            and isinstance(value['page'], str) and _PAGE_RE.fullmatch(value['page'])
            and type(value['active']) is bool and type(value['asleep']) is bool
            and value['why'] in ('sleep', 'motion', 'window', 'home', 'clock')
            and value['wake'] in ('none', 'motion') and value['mode'] in ('pass', 'off', 'full')):
        return False
    if not value['active']:
        return (not value['asleep'] and value['mode'] == 'pass' and value['wake'] == 'none'
                and value['why'] != 'sleep')
    if value['asleep']:
        return value['mode'] == 'off' and value['why'] == 'sleep' and value['wake'] == 'none'
    return value['mode'] == 'full' and value['wake'] == 'motion' and value['why'] not in ('clock', 'sleep')


def _held_directory(path, trust_root, owners):
    """No-follow walk from trust_root; every directory owned by `owners`, none group/other-writable."""
    if not os.path.isabs(path) or '..' in path.split('/'):
        raise ValueError('face sleep path untrusted')
    rel = os.path.relpath(path, trust_root)
    if rel.startswith('..'):
        raise ValueError('face sleep path outside trust root')
    fd = os.open(trust_root, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for part in [None] + ([] if rel == '.' else rel.split('/')):
            if part is not None:
                child = os.open(part, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                os.close(fd)
                fd = child
            info = os.fstat(fd)
            if info.st_uid not in owners or info.st_mode & 0o022:
                raise ValueError('face sleep ancestor untrusted')
        held, fd = fd, None
        return held
    finally:
        if fd is not None:
            os.close(fd)


def _trusted_feed_bytes(path, trust_root, owners, limit=4096):
    parent = _held_directory(os.path.dirname(path), trust_root, owners)
    try:
        fd = os.open(os.path.basename(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        info = os.fstat(fd)
        if not (stat.S_ISREG(info.st_mode) and info.st_uid in owners and not info.st_mode & 0o022
                and info.st_nlink == 1 and 0 < info.st_size <= limit):
            raise ValueError('face sleep file untrusted')
        raw = os.read(fd, limit + 1)
        after = os.fstat(fd)
        identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        if len(raw) != info.st_size or identity(info) != identity(after):
            raise ValueError('face sleep file changed while read')
        return raw
    finally:
        os.close(fd)


def _strict_object(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError('duplicate key')
    return dict(pairs)


def _no_constant(name):
    raise ValueError('non-finite number')


class FaceSleepTracker:
    """Replay guard across polls of one long-running consumer (dim daemon, ui-state)."""
    RETIRED_MAX = 64

    def __init__(self):
        self.generation = None
        self.seq = None
        self.body = None
        self.retired = []

    def accept(self, value, raw):
        generation, seq = value['generation'], value['seq']
        if generation in self.retired:
            return False
        if generation == self.generation:
            if seq < self.seq or (seq == self.seq and raw != self.body):
                return False
        elif self.generation is not None:
            self.retired = (self.retired + [self.generation])[-self.RETIRED_MAX:]
        self.generation, self.seq, self.body = generation, seq, raw
        return True


_FACE_TRACKER = FaceSleepTracker()


def _boot_id():
    with open('/proc/sys/kernel/random/boot_id') as f:
        return f.read().strip()


def _face_owners(cfg):
    owners = {0}
    try:
        owners.add(pwd.getpwnam(cfg['FACE_SLEEP_OWNER']).pw_uid)
    except (KeyError, TypeError):
        pass
    return frozenset(owners)


def _feed_frame(path, valid, tracker, monotonic, boot_id, trust_root, owners):
    """One trusted control feed read: (status, frame, observed_ms). The face Sleep feed and the
    camera view feed share every rule here: held no-follow walk, owner/mode/single link/size,
    strict JSON, current boot, producer-monotonic age 0..3000 ms, replay guard."""
    try:
        raw = _trusted_feed_bytes(path, trust_root, owners)
    except FileNotFoundError:
        return 'missing', None, None
    except (OSError, ValueError):
        return 'invalid', None, None
    try:
        value = json.loads(raw, object_pairs_hook=_strict_object, parse_constant=_no_constant)
        current_boot = _boot_id() if boot_id is None else boot_id
    except (OSError, ValueError, UnicodeError, RecursionError):
        return 'invalid', None, None
    if not valid(value) or value['boot_id'] != current_boot:
        return 'invalid', None, None
    observed_ms = math.floor((time.monotonic() if monotonic is None else monotonic) * 1000)
    age = observed_ms - value['mono_ms']
    if not 0 <= age <= FACE_SLEEP_MAX_AGE_MS:
        return 'stale', None, None
    if not tracker.accept(value, raw):
        return 'invalid', None, None
    return 'fresh', value, observed_ms


def face_sleep_decision(cfg, monotonic=None, *, boot_id=None, tracker=None, trust_root='/', owners=None):
    """{'mode': 'off'|'full'|'pass', 'status': 'fresh'|'missing'|'stale'|'invalid', 'why'}."""
    status, value, observed_ms = _feed_frame(
        cfg['FACE_SLEEP_FILE'], face_sleep_valid, _FACE_TRACKER if tracker is None else tracker,
        monotonic, boot_id, trust_root, owners or _face_owners(cfg))
    if status != 'fresh':
        return {'mode': 'pass', 'status': status, 'why': None}
    return {'mode': value['mode'], 'status': 'fresh', 'why': value['why'], 'frame': value, 'observed_ms': observed_ms}


# ---------------------------------------------------------------- owner camera view wake feed
# Written by lumenos-control each second while the owner's "Look in" view is starting or held
# (and while its sign lingers).
# Exact shape: the face Sleep envelope (same types and bounds) plus "view": true, nothing else.
# It has its own seq stream, so its own replay guard. Anything else is the same as no file.
# Owner wake: the named reasons a control feed may light the screen inside the face Sleep window.
# Only the owner's own camera view today; a later owner alert would add its own feed and name here.
OWNER_WAKE_CAMERA_VIEW = 'camera-view'
OWNER_WAKE_REASONS = frozenset({OWNER_WAKE_CAMERA_VIEW})
CAMERA_VIEW_FIELDS = frozenset({'schema', 'boot_id', 'generation', 'seq', 'mono_ms', 'valid_for_ms', 'view'})
_VIEW_TRACKER = FaceSleepTracker()


def camera_view_valid(value):
    if not isinstance(value, dict) or set(value) != CAMERA_VIEW_FIELDS:
        return False
    ints = (('schema', 1, 1), ('seq', 1, 2**53 - 1), ('mono_ms', 0, 2**53 - 1),
            ('valid_for_ms', FACE_SLEEP_MAX_AGE_MS, FACE_SLEEP_MAX_AGE_MS))
    return (all(type(value[k]) is int and lo <= value[k] <= hi for k, lo, hi in ints)
            and isinstance(value['boot_id'], str) and _BOOT_RE.fullmatch(value['boot_id']) is not None
            and isinstance(value['generation'], str) and _GEN_RE.fullmatch(value['generation']) is not None
            and value['view'] is True)


def camera_view_decision(cfg, monotonic=None, *, boot_id=None, tracker=None, trust_root='/', owners=None):
    """{'view': bool, 'status': 'fresh'|'missing'|'stale'|'invalid'}; view is True only when fresh."""
    status, _, _ = _feed_frame(
        cfg.get('CAMERA_VIEW_FILE', DEFAULTS['CAMERA_VIEW_FILE']), camera_view_valid,
        _VIEW_TRACKER if tracker is None else tracker, monotonic, boot_id, trust_root, owners or _face_owners(cfg))
    return {'view': status == 'fresh', 'status': status}


def display_state(cfg, now=None, monotonic=None, local_now=None):
    """Read-only policy snapshot shared by the daemon and UI state bridge.

    This is intended brightness/awake policy, not a receipt of a sysfs write.
    Importing/calling this function never opens a camera or a backlight device.
    """
    live_mono = monotonic is None
    now = time.time() if now is None else now
    monotonic = time.monotonic() if live_mono else monotonic
    local_now = datetime.datetime.fromtimestamp(now) if local_now is None else local_now
    settings = load_settings(cfg['SETTINGS_FILE'])
    window = quiet_window(settings, local_now)
    idle = settings.get('idleSleepSec')
    if type(idle) in (int, float) and math.isfinite(idle) and 1 <= idle <= 86400:
        cfg = dict(cfg, IDLE_TIMEOUT=str(idle))
    state = presence_state(cfg, now, monotonic)
    reason = quiet_reason(cfg, settings, state, window)
    state.update(quiet=reason is not None, quietReason=reason, policy_api=POLICY_API)
    if reason is not None:
        hours = settings['quietHours'] if reason == 'hours' else {}
        wake = hours.get('allowManualWake') is True and manual_wake_active(cfg, window, now, monotonic)
        # Quiet never brightens. Stillness past the idle timeout still powers off. Quiet
        # hours without nightClock are fully dark, whatever moves and even with a dead feeder.
        lit = reason != 'hours' or hours.get('nightClock') is True
        state['mode'] = 'full' if wake else ('quiet' if lit and state['mode'] != 'off' else 'off')
    # An active face Sleep window (owner page: Schedules, "Let the face sleep at night") wins.
    face = face_sleep_decision(cfg, None if live_mono else monotonic)
    state['faceSleep'] = face
    if face['mode'] == 'off':
        state.update(mode='off', quiet=True, quietReason='face-sleep')
    elif face['mode'] == 'full':
        state.update(mode='full', quiet=False, quietReason=None)
    # Owner is looking in: the sign must be visible, so the screen is on at full whatever idle,
    # dark, quiet hours, the pre-off dim or the face Sleep window say. Sleep is for the display
    # at rest, not a ban on showing something (owner decision 2027-01-01). This is the one
    # "owner wake": OWNER_WAKE_REASONS names every feed that may light a sleeping screen, and
    # there is one. No state is kept: when the feed stops, the next read is the policy above
    # again (Sleep included), and a stale, replayed or foreign feed is the same as no feed.
    view = camera_view_decision(cfg, None if live_mono else monotonic)
    state['cameraView'] = view
    state['ownerWake'] = None
    if view['view']:
        if face['mode'] == 'off':
            # Said inside faceSleep too: the released UI state bridge copies that object whole,
            # so control can tell "lit by an owner wake" from "asleep" without a UI release.
            state['ownerWake'] = OWNER_WAKE_CAMERA_VIEW
            state['faceSleep'] = dict(face, ownerWake=OWNER_WAKE_CAMERA_VIEW)
        state.update(mode='full', quiet=False, quietReason=None)
    state['awake'] = state['mode'] != 'off'
    # Kernel time/boot and the exact source frame bind the replica's evidence. This is
    # intent only: root application waits for a compatible UI observation below.
    try:
        state['boot_id'] = _boot_id()
    except OSError:
        state['boot_id'] = None
    state['mono_ms'] = face.get('observed_ms', math.floor(monotonic * 1000))
    return state


def display_mode(cfg, now=None, monotonic=None, local_now=None):
    return display_state(cfg, now, monotonic, local_now)['mode']


def face_replica(value, monotonic, boot_id):
    """Fresh API2 replica and validated frame, or None. Fail-awake GUI is not consent."""
    if not isinstance(value, dict) or type(value.get('policy_api')) is not int or value['policy_api'] != POLICY_API:
        return None
    if value.get('policyStatus') != 'shared-policy' or value.get('boot_id') != boot_id:
        return None
    stamp = value.get('mono_ms')
    if type(stamp) is not int or not 0 <= math.floor(monotonic * 1000) - stamp <= UI_OBS_MAX_MS:
        return None
    face = value.get('faceSleep')
    if not isinstance(face, dict) or face.get('status') != 'fresh':
        return None
    frame = face.get('frame')
    if not face_sleep_valid(frame) or frame['boot_id'] != boot_id:
        return None
    if not 0 <= stamp - frame['mono_ms'] <= FACE_SLEEP_MAX_AGE_MS:
        return None
    if face.get('mode') != frame['mode'] or face.get('why') != frame['why']:
        return None
    return frame


def read_ui_replica(cfg):
    owners = {0}
    try:
        owners.add(pwd.getpwnam(cfg['UI_STATE_OWNER']).pw_uid)
    except (KeyError, TypeError):
        return None
    try:
        raw = _trusted_feed_bytes(cfg['UI_STATE_FILE'], '/', owners, limit=16384)
        value = json.loads(raw, object_pairs_hook=_strict_object, parse_constant=_no_constant)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, UnicodeError, RecursionError):
        return None


class FaceOffGate:
    """Keep the panel lit until the UI has continuously observed Off for capture-stop grace.

    New producer seqs may arrive every second while ui-state samples every two seconds;
    a same-generation, earlier Off frame must have been fresh when UI observed it;
    the UI observation has its own fixed 5s deadline, never refreshed by a reread.
    Missing/old/invalid evidence immediately restores light and restarts the grace.
    """
    def __init__(self):
        self.since = None
        self.generation = None

    def decide(self, state, ui, monotonic):
        face = state.get('faceSleep', {})
        if face.get('mode') != 'off':
            self.since = self.generation = None
            return state
        if state.get('ownerWake') in OWNER_WAKE_REASONS and state.get('mode') != 'off':
            # Lit by an owner wake inside the Sleep window: nothing to hold back, and the Off
            # that follows it waits for the UI to observe Off again, as every Off does.
            self.since = self.generation = None
            return dict(state, faceOffStatus='owner-wake')
        frame = face.get('frame')
        ack = face_replica(ui, monotonic, state.get('boot_id'))
        confirmed = (face.get('status') == 'fresh' and face_sleep_valid(frame) and ack is not None
                     and frame['boot_id'] == state.get('boot_id')
                     and 0 <= math.floor(monotonic * 1000) - frame['mono_ms'] <= FACE_SLEEP_MAX_AGE_MS
                     and ack['mode'] == 'off' and ui.get('awake') is False and ui.get('backlightMode') == 'off'
                     and ack['generation'] == frame['generation'] and ack['seq'] <= frame['seq']
                     and ack['mono_ms'] <= frame['mono_ms'])
        if not confirmed:
            self.since = self.generation = None
        elif self.since is None or self.generation != frame['generation'] or monotonic < self.since:
            self.since, self.generation = monotonic, frame['generation']
        if confirmed and monotonic - self.since >= FACE_OFF_GRACE_S:
            return dict(state, faceOffStatus='confirmed')
        return dict(state, mode='full', awake=True, quiet=False, quietReason=None,
                    faceOffStatus='waiting-for-ui' if not confirmed else 'capture-stop-grace')


def backlight_state(cfg, *, gate, now=None, monotonic=None):
    """Root application seam, distinct from the replica's read-only desired policy."""
    state = display_state(cfg, now, monotonic)
    ui = read_ui_replica(cfg) if state.get('faceSleep', {}).get('mode') == 'off' else None
    monotonic = time.monotonic() if monotonic is None else monotonic
    return gate.decide(state, ui, monotonic)


def find_backlight(path):
    if path != "auto":
        return path
    base = "/sys/class/backlight"
    try:
        entries = sorted(os.listdir(base))
    except FileNotFoundError:
        return None
    return os.path.join(base, entries[0]) if len(entries)==1 else None


def read_scalar(path):
    """Read one bounded native scalar without following a link or blocking on FIFO."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 128:
            raise ValueError('presence scalar must be a bounded regular file')
        body = os.read(fd, 129)
        if not 0 < len(body) <= 128:
            raise ValueError('invalid presence scalar length')
        return float(body)
    finally:
        os.close(fd)


def presence_state(cfg, now=None, monotonic=None):
    """A live feeder heartbeat distinguishes stillness from a dead/stuck feeder."""
    now=time.time() if now is None else now
    monotonic=time.monotonic() if monotonic is None else monotonic
    unavailable = {'mode': 'full', 'status': 'unavailable', 'presenceAge': None}
    try:
        last=read_scalar(cfg['PRESENCE_FILE'])
        heartbeat=read_scalar(cfg['SOURCE_HEARTBEAT_FILE'])
        if not all(math.isfinite(v)for v in (last,heartbeat)) or last>now+1:return unavailable
        age=monotonic-heartbeat
        if age<0 or age>float(cfg['SOURCE_MAX_AGE']):return unavailable
    except (OSError,ValueError):return unavailable
    idle=now-last;timeout=float(cfg['IDLE_TIMEOUT']);lead=float(cfg['PREDIM_LEAD'])
    mode='off' if idle>=timeout else ('predim' if lead>0 and idle>=max(0,timeout-lead) else 'full')
    return {'mode': mode, 'status': 'fresh', 'presenceAge': max(0.0, idle)}


def presence_mode(cfg, now=None, monotonic=None):
    return presence_state(cfg, now, monotonic)['mode']


def read_int(p, default=None):
    try:
        with open(p) as f:
            return int(f.read().strip())
    except Exception:
        return default


# ---------------------------------------------------------------- applied backlight evidence
# display_state() above is INTENT. This is what was APPLIED: after every attempt the root dimmer
# reads the backlight's own files back and publishes what they say. Control requires it (fresh,
# this boot, root-owned) before and throughout an owner camera view, because a failed unblank
# write would otherwise leave the "Camera is being viewed" sign painted on a dark panel.
BACKLIGHT_STATE_MAX_AGE_MS = 3000
BACKLIGHT_STATE_FIELDS = frozenset({'schema', 'boot_id', 'generation', 'seq', 'mono_ms', 'valid_for_ms',
                                    'mode', 'power', 'brightness', 'level', 'max_brightness', 'lit'})


class Backlight:
    """One backlight device. Nothing is remembered as done: every step starts from a read-back,
    so a failed write is simply tried again on the next poll."""

    def __init__(self, path, levels, *, ramp_ms=0.0, sleep=None, log=None):
        self.power_path = os.path.join(path, 'bl_power')
        self.bright_path = os.path.join(path, 'brightness')
        self.levels, self.ramp_ms = levels, ramp_ms
        self.sleep = sleep or (lambda seconds: time.sleep(seconds))
        self.log = log or (lambda text: print(text, file=sys.stderr))

    def write(self, path, value):
        try:
            with open(path, 'w') as f:
                f.write(str(value))
            return True
        except Exception as error:
            self.log(f"[lumenos-dim] write {path} failed: {error}")
            return False

    def read(self):
        """(power, brightness) as the files say now. power: 'on' (bl_power read as 0), 'off' (read
        as any other value), 'absent' (no such file: ENOENT and nothing else) or 'unknown' (any
        other error, or unreadable content); brightness: int or None."""
        try:
            os.lstat(self.power_path)
            value = read_int(self.power_path)
            power = 'unknown' if value is None else 'on' if str(value) == FB_BLANK_UNBLANK else 'off'
        except FileNotFoundError:
            power = 'absent'
        except OSError:
            power = 'unknown'
        return power, read_int(self.bright_path)

    def ramp(self, frm, to):
        if frm == to:
            return
        steps = min(abs(to - frm), 30) or 1
        dt = (self.ramp_ms / 1000.0) / steps
        for i in range(1, steps + 1):
            if not self.write(self.bright_path, round(frm + (to - frm) * i / steps)):
                return  # the next poll starts again from what the file says
            self.sleep(dt)

    def apply(self, mode, *, ramp=True):
        """One attempt to make the panel match `mode`, from what the files say now. Returns read()."""
        power, level = self.read()
        if mode == 'off':
            if level != 0:
                self.ramp(level, 0) if ramp and level is not None else self.write(self.bright_path, 0)
            if power not in ('off', 'absent'):
                self.write(self.power_path, FB_BLANK_POWERDOWN)  # brightness 0 still cuts pwm_bl without it
        else:
            want = self.levels[mode]
            if power not in ('on', 'absent'):
                if level not in (0, None):
                    self.write(self.bright_path, 0)  # light comes up from dark once power is on
                self.write(self.power_path, FB_BLANK_UNBLANK)
                power, level = self.read()
            if power in ('on', 'absent') and level != want:
                self.ramp(level, want) if ramp and level is not None else self.write(self.bright_path, want)
        return self.read()

    def evidence(self, mode, observed=None):
        """The fields of the published record for `mode`. lit: bl_power was READ as on and
        brightness is exactly this mode's non-zero level. A backlight with no power file is still
        dimmed by brightness, but can never say lit: nothing attests its power."""
        power, level = self.read() if observed is None else observed
        want = 0 if mode == 'off' else self.levels[mode]
        return {'mode': mode, 'power': power, 'brightness': level, 'level': want,
                'lit': bool(mode != 'off' and power == 'on' and want > 0 and level == want)}


class BacklightStatePublisher:
    """Atomic 0644 record in a root-owned directory; seq and generation as the control feeds."""

    def __init__(self, path, max_brightness, *, generation=None, log=None):
        self.path, self.max_brightness = path, max_brightness
        self.generation = generation or os.urandom(16).hex()
        self.seq, self.failed = 0, False
        self.log = log or (lambda text: print(text, file=sys.stderr))

    def publish(self, fields, monotonic=None):
        self.seq += 1
        try:
            record = dict(fields, schema=1, boot_id=_boot_id(), generation=self.generation, seq=self.seq,
                          mono_ms=math.floor((time.monotonic() if monotonic is None else monotonic) * 1000),
                          valid_for_ms=BACKLIGHT_STATE_MAX_AGE_MS, max_brightness=self.max_brightness)
            raw = (json.dumps(record, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()
            folder = os.open(os.path.dirname(self.path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            name = '.backlight-%s.tmp' % os.urandom(8).hex()
            try:
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=folder)
                try:
                    os.write(fd, raw)
                    os.fchmod(fd, 0o644)
                finally:
                    os.close(fd)
                os.replace(name, os.path.basename(self.path), src_dir_fd=folder, dst_dir_fd=folder)
            finally:
                try:
                    os.unlink(name, dir_fd=folder)
                except OSError:
                    pass
                os.close(folder)
            self.failed = False
            return record
        except (OSError, ValueError, TypeError) as error:
            if not self.failed:
                self.log(f"[lumenos-dim] backlight state not published: {type(error).__name__}")
            self.failed = True  # no record: control treats the panel as not known lit
            return None


def main():
    restoring=sys.argv[1:]==['--restore']
    try:
        cfg = load_conf(os.environ.get("LUMENOS_DIM_CONF", "/etc/lumenos/dim.conf"))
    except ValueError:
        if not restoring:raise
        # Restore is best-effort even after an invalid edited config; only the
        # unambiguous single-device default may be used as a fallback.
        cfg=dict(DEFAULTS)
    bl = find_backlight(cfg["BACKLIGHT_PATH"])
    if not bl:
        print("[lumenos-dim] no backlight device found", file=sys.stderr)
        sys.exit(1)

    maxb = read_int(os.path.join(bl, "max_brightness"), 100) or 100

    def pct(p):
        return max(0, min(maxb, round(float(p) / 100.0 * maxb)))

    FULL = pct(cfg["FULL_PCT"])
    PREDIM = pct(cfg["PREDIM_PCT"])
    LEVEL = {"full": FULL, "predim": PREDIM, "quiet": max(1, pct(cfg["QUIET_PCT"]))}
    idle_to = float(cfg["IDLE_TIMEOUT"])
    lead = float(cfg["PREDIM_LEAD"])
    predim_at = max(0.0, idle_to - lead)
    poll = float(cfg["POLL_MS"]) / 1000.0
    pfile = cfg["PRESENCE_FILE"]
    panel = Backlight(bl, LEVEL, ramp_ms=float(cfg["RAMP_MS"]))

    def wake_full(*_):
        panel.apply('full', ramp=False)
        sys.exit(0)

    if restoring:
        panel.apply('full', ramp=False);return
    if sys.argv[1:]:raise ValueError('unsupported dim argument')

    signal.signal(signal.SIGTERM, wake_full)
    signal.signal(signal.SIGINT, wake_full)
    evidence = BacklightStatePublisher(cfg.get('BACKLIGHT_STATE_FILE', DEFAULTS['BACKLIGHT_STATE_FILE']), maxb)

    # Apply the policy before initial illumination; no full-bright startup flash
    # inside a quiet window. Administrative stop/--restore retains fail-bright.
    off_gate = FaceOffGate()
    mode = backlight_state(cfg, gate=off_gate)['mode']
    evidence.publish(panel.evidence(mode, panel.apply(mode, ramp=False)))
    print(f"[lumenos-dim] bl={bl} max={maxb} FULL={FULL} PREDIM={PREDIM} QUIET={LEVEL['quiet']} "
          f"off@{idle_to}s predim@{predim_at}s presence={pfile}", flush=True)

    while True:
        mode = backlight_state(cfg, gate=off_gate)['mode']
        # Never "done" from memory: each poll reads the files, writes what differs (a failed
        # write is retried here half a second later) and publishes what they say afterwards.
        evidence.publish(panel.evidence(mode, panel.apply(mode)))
        time.sleep(poll)


if __name__ == "__main__":
    main()
