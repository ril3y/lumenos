#!/usr/bin/env python3
"""lumenos-ui-state — bridge the sensors to the LumenOS UI.

Reads the two sensor contracts already on the mirror:
  * ambient light  -> /run/lumenos/light.json   {"ok":true,"level":0..1,...}  (lumenos-lightsensor)
  * motion/presence-> the installed dimmer's shared, read-only policy snapshot:
    /run/lumenos/presence epoch + presence-health monotonic liveness, idle/quiet settings

and writes a tiny state file the UI polls:
  {"scene":"day|sunset|night","awake":true,"auto":true,"light":0.37,"ts":...}

Mapping (all tunable by env):
  light level >= DAY_AT      -> day
  SUNSET_AT <= level < DAY_AT-> sunset
  level < SUNSET_AT          -> night
Fail-safe, matching the dimmer's philosophy:
  * no/stale light.json -> fall back to the clock (time-of-day scene)
  * no/stale presence heartbeat or unavailable policy -> awake=True, except valid quiet hours

The policy module is /opt/lumenos/dim/lumenos-dim.py (root-owned, no writable or
symlink path components). Importing it never opens backlight/camera devices. Its
display_state() is also used by the root dimmer, so GUI pixels and backlight use
the same policy. backlightMode reports INTENT, not a confirmed hardware write.
API2 includes same-boot monotonic evidence and the validated face frame. Root waits
for an Off observation before applying schedule-Off; an unavailable/old replica
keeps that application bright and cannot qualify microphone consent in control.

--sim cycles the scenes every SIM_SECS with awake=True, so a host preview shows
the transitions with no camera attached.
"""
import json
import importlib.util
import math
import os
from pathlib import Path
import stat
import sys
import tempfile
import time

LIGHT = os.environ.get("LIGHT_FILE", "/run/lumenos/light.json")
OUT = os.environ.get("STATE_OUT", "/run/lumenos/ui/state.json")
PERIOD = float(os.environ.get("UI_STATE_PERIOD", "2.0"))
DAY_AT = float(os.environ.get("DAY_AT", "0.45"))        # level >= this => day
SUNSET_AT = float(os.environ.get("SUNSET_AT", "0.18"))  # level >= this => sunset, else night
LIGHT_MAX_AGE = float(os.environ.get("LIGHT_MAX_AGE", "30"))
SIM_SECS = float(os.environ.get("SIM_SECS", "6"))
POLICY_PATH = Path('/opt/lumenos/dim/lumenos-dim.py')
_POLICY = None


def read_json(path):
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 16384:
            return None
        body = os.read(fd, 16385)
        value = json.loads(body) if len(body) <= 16384 else None
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, UnicodeError):
        return None
    finally:
        if fd is not None:
            os.close(fd)


def load_policy(path=POLICY_PATH, owner=0, trust_root=Path('/')):
    """Execute only a trusted installed system module, never served UI input."""
    path, trust_root = Path(path), Path(trust_root)
    if not path.is_absolute() or '..' in path.parts or not path.is_relative_to(trust_root) or path.suffix != '.py':
        raise ValueError('policy path escapes trust root')
    current = path
    while True:
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
            raise ValueError('dim policy path must be trusted and not writable by others')
        if current == trust_root:
            break
        current = current.parent
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size > 128 * 1024:
        raise ValueError('invalid dim policy module type/size')
    spec = importlib.util.spec_from_file_location('lumenos_ui_dim_policy', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if getattr(module, 'POLICY_API', None) != 2 or not callable(getattr(module, 'display_state', None)):
        raise ValueError('unsupported dim policy API')
    return module


def get_policy():
    global _POLICY
    if _POLICY is None:
        _POLICY = load_policy()
    return _POLICY


def time_of_day():
    h = time.localtime().tm_hour
    if 7 <= h < 17:
        return "day"
    if 17 <= h < 20:
        return "sunset"
    return "night"


def scene_for_level(level):
    if level >= DAY_AT:
        return "day"
    if level >= SUNSET_AT:
        return "sunset"
    return "night"


def compute(now=None, monotonic=None, policy=None, config=None):
    live_wall, live_mono = now is None, monotonic is None
    now = time.time() if now is None else now
    monotonic = time.monotonic() if monotonic is None else monotonic
    # --- scene from ambient light, else clock ---
    lj = read_json(LIGHT)
    level = None
    if lj and lj.get("ok") is True:
        value, stamp = lj.get('level'), lj.get('ts')
        if (type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1 and
                type(stamp) in (int, float) and math.isfinite(stamp) and -1 <= now - stamp <= LIGHT_MAX_AGE):
            level = float(value)
    scene = scene_for_level(level) if level is not None else time_of_day()

    # --- awake from presence (fail-safe awake) ---
    decision = {'awake': True, 'mode': 'full', 'status': 'unavailable', 'presenceAge': None, 'quiet': False}
    policy_status = 'unavailable'
    try:
        policy = get_policy() if policy is None else policy
        if getattr(policy, 'POLICY_API', None) != 2:
            raise ValueError('face-aware dim policy required')
        config = policy.load_conf(os.environ.get('LUMENOS_DIM_CONF', '/etc/lumenos/dim.conf')) if config is None else config
        # Live policy timestamps its actual face-file observation, after config/IO work.
        # Explicit clocks remain deterministic for offline fixtures.
        decision = policy.display_state(config, None if live_wall else now, None if live_mono else monotonic)
        policy_status = 'shared-policy'
    except (OSError, ValueError, ImportError, SyntaxError, AttributeError, TypeError):
        pass  # No source/config/module may strand the GUI asleep.

    return {
        "scene": scene,
        "awake": decision['awake'],
        "auto": True,
        "light": round(level, 3) if level is not None else None,
        "source": "light" if level is not None else "clock",
        "policy_api": 2,
        "boot_id": decision.get('boot_id'),
        "mono_ms": decision.get('mono_ms'),
        "policyStatus": policy_status,
        "presenceStatus": decision['status'],
        "presenceAge": decision['presenceAge'],
        "backlightMode": decision['mode'],
        "quiet": decision['quiet'],
        "quietReason": decision.get('quietReason'),
        # Face Sleep time power feed as the shared policy saw it: {mode, status, why} or None.
        "faceSleep": decision.get('faceSleep'),
        "ts": round(now, 2),
    }


def write_state(rec):
    d = os.path.dirname(OUT) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.ui-state-', dir=d)
    try:
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, 'w') as f:
            json.dump(rec, f, allow_nan=False)
            f.write('\n')
        os.replace(tmp, OUT)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main():
    sim = "--sim" in sys.argv[1:]
    scenes = ["day", "sunset", "night"]
    i = 0
    last_flip = 0.0
    print(f"[ui-state] out={OUT} sim={sim} day>={DAY_AT} sunset>={SUNSET_AT}", flush=True)
    while True:
        if sim:
            now = time.time()
            if now - last_flip >= SIM_SECS:
                i = (i + 1) % len(scenes)
                last_flip = now
            rec = {"scene": scenes[i], "awake": True, "auto": True,
                   "light": None, "source": "sim", "ts": round(now, 2)}
        else:
            rec = compute()
        write_state(rec)
        time.sleep(PERIOD)


if __name__ == "__main__":
    main()
