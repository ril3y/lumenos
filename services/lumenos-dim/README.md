# lumenos-dim — motion-gated backlight power-off

Turns the Mirror's backlight **off** when no motion/presence is detected, and back
on (full) the moment motion returns. Reduces LCD image persistence, power draw and
heat during the long idle stretches a wall mirror spends unattended.

On this hardware the panel is an **LVDS LCD** (`/sys/class/backlight/backlight`,
`pwm_bl`, 0–100 scale) — so this is backlight control, not OLED burn-in protection;
the benefit is persistence + power/heat. OFF is a true power-off: `brightness 0`
**and** `bl_power = 4` (FB_BLANK_POWERDOWN).

## Components

| File | Role |
|---|---|
| `lumenos-dim.py` | The dimmer daemon. Reads presence, powers the backlight off/on. The durable piece. |
| `lumenos-presence-cam.py` | **Provisional** motion source: tiny GRAY8 camera frames via GStreamer, frame-diff → presence. |
| `dim.conf` | Config → `/etc/lumenos/dim.conf`. |
| `lumenos-dim.service` / `lumenos-presence-cam.service` | systemd units. |

## Presence contract (the clean seam)

`lumenos-dim` never touches the camera. It only reads **`/run/lumenos/presence`**,
a file whose contents are the epoch seconds of the last detected motion, written
atomically (temp + rename). Any source can feed it:

- `lumenos-presence-cam` (shipped here, provisional)
- the planned **`lumenos-gesture`** service (intended to emit this same signal and
  then **supersede** the camera feeder — disable `lumenos-presence-cam` at that point)
- a hardware PIR, or a manual test: `date +%s > /run/lumenos/presence`

Fail-safe: if the presence file is **missing/unreadable** (no source at all), the
dimmer stays at **FULL** — it will never strand the panel dark because a feeder died.

`lumenos-dim.py` exposes `POLICY_API=2` (face-aware: adds the kernel `boot_id`/`mono_ms`
clock and the face Sleep-time `faceSleep` frame; API1 had neither) and a read-only
`display_state()` snapshot: mode (`full|predim|quiet|off`), awake, presence health/age and quiet-hours state. The UI
state worker loads this root-owned installed module at
`/opt/lumenos/dim/lumenos-dim.py` and uses the same decision. Importing it does not
run the daemon or open a camera/backlight. The UI worker must use the same
`LUMENOS_DIM_CONF` and environment overrides as the daemon. Restart both after a
code update; they intentionally do not hot-load Python source. Missing/old/untrusted
policy falls back awake, with `policyStatus=unavailable`. `backlightMode` in UI JSON
is **intended policy**, not a measurement or proof of an applied sysfs write.

## Behaviour

```
motion now ............................. FULL
no motion for (IDLE_TIMEOUT - PREDIM_LEAD) ... dim to PREDIM_PCT  (the "about to sleep" cue)
no motion for IDLE_TIMEOUT .............. backlight OFF (power-off)
motion again ............................ power on + ramp to FULL
```

Set `PREDIM_LEAD=0` to cut straight to off with no dim cue. Defaults: off after
60 s idle, 10 s dim cue before that.

## Face Sleep time (owner page: Schedules, "Let the face sleep at night")

The owner's face Sleep time is the one source of the night schedule. lumenos-control evaluates it and
publishes `/run/lumenos-control/face-sleep.json` every second (schema 1, see the control server README
"Face schedule and backlight" and `tests/fixtures/face-sleep/`). `display_state()` reads it through
`face_sleep_decision()`, so the root dimmer and `lumenos-ui-state` act on the same decision:

| feed | backlight |
|---|---|
| fresh `mode:off` (inside the Sleep window, nobody waking it) | **off** (brightness 0 + bl_power 4), `quietReason: face-sleep`; beats quietHours/nightClock/dark/idle |
| fresh `mode:full` (inside the window, motion wake on and a live hold) | full |
| `mode:pass`, missing, stale (>3000 ms by the producer's monotonic stamp), wrong boot, untrusted file/ancestor, bad shape, replayed/backwards seq, retired generation | the policy below, unchanged |

The read is a held no-follow walk from `/`: every directory and the file must be owned by root or
`FACE_SLEEP_OWNER` (default `lumenos-control`) and not group/other writable; the file must be a single-link
regular file of at most 4096 bytes. `lumenos-ui-state` runs as `mirror`, which needs membership of the
`lumenos-control` group to traverse the 0750 runtime directory. `state.json` carries `faceSleep`
(`{mode, status, why}`) for diagnostics. The dimmer service itself must be running (Services → Backlight
dimmer) for any of this to reach the panel.

## Owner camera view ("Look in")

While the owner is looking in through the camera, lumenos-control writes
`/run/lumenos-control/camera-view.json` every second: the face Sleep envelope plus `"view": true`
and nothing else (`schema` 1, `boot_id`, `generation`, `seq`, `mono_ms`, `valid_for_ms` 3000).
`camera_view_decision()` reads it with the face Sleep feed's own reader (`_feed_frame()`: same
trusted walk, owner, boot, 0..3000 ms producer-monotonic age and replay guard, with a separate
seq stream). Fresh and `view` true puts the screen on at **full**, over idle, pre-off dim, dark room
and quiet hours, so the "Camera is being viewed" sign is visible. It also beats a fresh face Sleep
`mode:off` (owner decision 2027-01-01: Sleep is for the display at rest, not a ban on showing
something). That is the one **owner wake**: `OWNER_WAKE_REASONS` is `{"camera-view"}` and nothing
else may light a sleeping screen (motion, cards, apps and voice are as before). Anything else is
the same as no file, and nothing is latched: at most 3000 ms after the last write the policy
below applies again, Sleep included. `display_state()` carries `cameraView` (`{view, status}`)
and `ownerWake` (`"camera-view"` only while the feed is what overrides a Sleep `off`, else null);
the same word is added inside `faceSleep` (`faceSleep.ownerWake`, beside the unchanged `off`
frame), because the released `lumenos-ui-state` copies that object whole into `state.json`: that
is how control knows the shared policy lit the panel for the view, with no UI release. The root
application guard (`FaceOffGate`) lights at once for an owner wake (`faceOffStatus: owner-wake`);
the Off that follows waits, as every Sleep Off does, for the UI record to observe Off again and
then 9 s, so the panel goes dark about 9 to 12 s after the sign is gone. Brightness is `FULL_PCT`
(the same level as any awake screen; there is no separate night level).

### Applied backlight evidence (`/run/lumenos/backlight.json`)

Everything above is **intent**. What was **applied** is a separate, root-written record. Each poll
(`POLL_MS`, 500 ms) `main()` keeps nothing as "done": `Backlight.apply(mode)` reads `bl_power` and
`brightness`, writes what differs (a failed write is logged and tried again on the next poll; there
is no latched "powered" flag), reads both files back, and `BacklightStatePublisher` publishes what
they say: `schema` 1, `boot_id`, `generation`, `seq`, `mono_ms`, `valid_for_ms` 3000, `mode` (the
policy mode being applied), `power` (`on` = `bl_power` read as 0, `off`, `absent` = no such file (ENOENT only; any other error is `unknown`),
`unknown`), `brightness` (read back), `level` (what this mode means), `max_brightness` and `lit`
(power positively read as `on`, and brightness read back equal to a non-zero level; a backlight
without `bl_power` is still dimmed by brightness but never says `lit`, so it cannot attest a camera view). Atomic replace, 0644,
owner root, in `/run/lumenos` (tmpfiles: root, 0755), so the UI user and control can read it and
neither can write it. Control (`indicator.PanelState`) believes it only when root-owned, this
boot and 0..3000 ms old, and requires `lit` at `full` before and throughout every owner camera
view. The record is only written while this service runs: with the dimmer switched off or dead
there is no applied evidence, and the camera view is refused (`display_asleep`).

## Settings and quiet hours (offline implementation, target test pending)

The daemon re-reads `/etc/lumenos/settings.json` every poll, so validated Settings
changes need no daemon restart. A numeric `idleSleepSec` from 1 to 86400 overrides
`IDLE_TIMEOUT`. Missing/invalid settings retain the configured presence behavior.
The privileged settings writer/native web bridge is a separate integration; a
browser preview preference does not change this file.

```json
{"quietHours":{"enabled":true,"start":"22:00","end":"06:30","allowManualWake":false},"idleSleepSec":60}
```

Quiet hours use the system's local timezone and clock, including DST changes.
The start is inclusive, end exclusive, and overnight windows cross midnight;
equal endpoints disable the window. During a valid active window the backlight
stays OFF even on motion or a missing/dead presence source. The initial policy is
applied before illumination, avoiding a full-bright startup flash in quiet hours.
Outside it, the normal dead-source FULL fail-safe applies. Administrative stop,
SIGTERM/SIGINT and `--restore` still restore FULL; this is a service policy, not an
invariant against stopping the daemon. Clock/timezone correctness matters.

### One quiet level, three causes

Everything that dims the screen without turning it off goes through `quiet_reason()`
in `lumenos-dim.py` and lands on the same level, `QUIET_PCT` (default 5 %). Motion never
brightens past it, and stillness past `idleSleepSec` still powers the backlight off.

| `quietReason` | Cause | Switch |
|---|---|---|
| `hours` | inside the `quietHours` window | `quietHours.nightClock: true` gives the quiet level; without it the window is fully dark |
| `dark` | the room is dark | on by default; `"quietWhenDark": false` in settings.json ignores it |
| `idle` | no motion for a while | `"quietIdleSec": 300` in settings.json, or `QUIET_IDLE` in dim.conf; 0 = off |

`dark` comes from the presence feeder: mean luma of its camera frames (0-100 %), dark at or
under `DARK_BELOW` (8), lit at or over `LIT_ABOVE` (16), each held for `DARK_HOLD` (3 s),
published as 1/0 in `/run/lumenos/ambient-dark`. A flip either way also counts as motion.
The thresholds are PROVISIONAL: one lit room read 51 %; no dark-room reading has been taken,
and the screen's own glow and camera auto-exposure both move the number. Read it live with
`scripts/dim/mirror-dim.sh status` ("ambient"). `dark` and `idle` need a live feeder, so a
dead feeder still fails to FULL outside quiet hours.

`allowManualWake:true` reserves a **30-second** explicit tap/touch lease (configurable
with `MANUAL_WAKE_HOLD_SEC`); it never treats presence, swipes or a scene preference
as a manual tap. There is **no enabled event producer yet**. An eventual trusted
local input bridge must atomically write `/run/lumenos/manual-wake.json`, a root-owned,
non-symlink regular file not writable by group/others, in root-owned `/run/lumenos`:

```json
{"boot_id":"CURRENT_KERNEL_BOOT_ID","type":"tap","ts":1796533200.0,"ts_mono":1234.0}
```

`type` is `tap` or `touch`, `ts` is epoch seconds and `ts_mono` is monotonic seconds
from this boot. Events must be within the current quiet window and fresh by both
clocks; wrong-boot, future, stale or motion events cannot wake it. At expiry the
backlight returns OFF even if motion continues. Until the producer is implemented
and qualified, the UI must report manual wake unavailable. Offline tests use
regular temporary files and mocked clocks/input; no backlight or service is run.

## Privacy

The provisional feeder reads the **shared camera loopback** (`/dev/video10`, fed by
`camhub` — never the raw sensor `/dev/video0`, which `camhub` owns as sole producer),
captures **48×36 grayscale** at 5 fps, diffs consecutive frames in RAM, and stores
nothing. Motion is the percent of 3×3-pixel cells whose mean changed by more than
`PER_CELL` (10) after subtracting the frame's median change; `THRESHOLD` (3 %) is
provisional. A still scene measured 0.0–0.5 % on the unit; a person's score has not
been measured yet. The feeder also writes its latest scalar score to
`/run/lumenos/presence-score.json` for the debug overlay (`docs/debug-mode.md`);
nothing may act on that file. No images are written to disk. It stays gated/provisional until the
`lumenos-gesture` service emits presence directly.

## Deploy (not auto-run; on-glass test is user-watched / tone-first)

Image integration includes both units and sources, skipped unless the explicit
`enable-dim-prototype` / `enable-presence-cam-prototype` files exist under
`/etc/lumenos/sensors/`. These are absent in generic images. The feeder consumes
camhub's patched loopback, and node/format/freshness/motion behavior still needs
user-watched qualification. Do not enable it alongside another presence writer.

The image version also requires `/run/lumenos/presence-health`: monotonic seconds
refreshed on every complete frame, including still frames. Missing/stale/invalid
heartbeat means FULL, distinguishing a dead feeder from stillness. A replacement
gesture/PIR feeder must supply that heartbeat or adapt the contract; an epoch
motion timestamp alone is insufficient. Config accepts inline comments. Stop
restores the configured backlight through the same helper, without restart loops.

At boot the feeder can start before camhub's first frame reaches `/dev/video10`
(camhub is `Type=simple`, so systemd counts it started at once). The feeder retries
opening the loopback every `STARTUP_RETRY` seconds (default 2) until a whole frame
arrives, for at most `STARTUP_WAIT` seconds (default 30), then exits with an error.
Every read in that wait is bounded too: a capture that stays alive without sending a
whole frame is stopped at the deadline. The unit stays `Restart=no`: this bounded
wait replaces a systemd restart loop. A capture that ends after frames have flowed
still exits at once. Before the wait the feeder writes one presence timestamp, a
deliberate start-bright seed so the display stays awake while the camera comes up.
It is not a frame: only real frames refresh `/run/lumenos/presence-health`, so
during the wait the feeder reads as not reporting.
Shared `/run/lumenos` is tmpfiles-owned and survives either service stopping.
It remains root-owned0755; the mirror worker writes only its mirror-owned0755
`/run/lumenos/ui/` subdirectory. Private full camera captures remain root0700
under `capture/`. Do not grant the browser ownership of the shared sensor root.

```
install -D -m0755 lumenos-dim.py            /opt/lumenos/dim/lumenos-dim.py
install -D -m0755 lumenos-presence-cam.py   /opt/lumenos/dim/lumenos-presence-cam.py
install -D -m0644 dim.conf                   /etc/lumenos/dim.conf
install -D -m0644 lumenos-dim.service        /etc/systemd/system/lumenos-dim.service
install -D -m0644 lumenos-presence-cam.service /etc/systemd/system/lumenos-presence-cam.service
systemctl daemon-reload
# Only after a user-watched qualification and deliberate marker installation:
# systemctl start lumenos-presence-cam.service lumenos-dim.service
# Do not enable at boot as part of staging these prototype sources.
```

For a camera-free watched test, use separate temporary presence/heartbeat paths
in a test config. A bounded test producer must keep the monotonic heartbeat fresh
while the last-motion epoch ages; a one-time `date` write alone cannot test sleep.
Verify FULL -> pre-dim -> OFF, motion wake, heartbeat loss -> FULL within the
configured maximum age, and service stop -> FULL. Do not replace a live presence
writer's files or launch two writers. Check valid quiet hours separately: they
intentionally keep OFF despite motion or dead-source fail-bright. Keep an SSH
rollback ready (`systemctl stop lumenos-dim` / helper `--restore`).
