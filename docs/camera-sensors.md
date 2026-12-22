# Camera light and motion readings

> **2026-12-22:** `lumenos-motion` (`/run/lumenos/motion.json`) is **retired**. Motion and presence
> come from `lumenos-presence-cam` (shown as "Motion & presence" in Services), which writes the
> shared `/run/lumenos/presence` signal that the display state, dimmer and motion pages read.
> The motion sections below are kept as history.

The image includes `lumenos-lightsensor.service` but does **not** enable it
(nor camhub, lumenos-dim or lumenos-presence-cam):
the owner turns each on in the owner site's Services view (Manual/Automatic),
which writes the prototype opt-in marker and the boot link together. Each pulls
in camhub through `Wants=` when started. A generic image with any of their boot
links is refused by `image/check-image-profile.py`, and `derive-from-parent.py`
removes the links an older parent image carried.
Both consume camhub's UYVY loopback (`/dev/video10`
by default); neither starts another physical-camera stream or changes kernel
configuration. They have no NetworkManager/SSH/firstboot ordering dependency.
These are userspace sensor publishers, not backlight/compositor policy drivers.

**Hard dependency:** concurrent loopback readers with repeated stream/REQBUFS
teardown require `v4l2loopback0.13.2` **plus**
`kernel/v4l2loopback-0.13.2-mirror.patch`. The unmodified reference module is
unsupported for this pattern: the downstream patch removes the single-reader
STREAMON rejection and avoids resetting the shared ring on each reader's
REQBUFS/teardown. Camhub must remain the sole producer and format owner. Both
samplers consume the loopback without changing its format; ALS separately writes
physical-sensor exposure controls, which is why its ownership issue remains open.

The source-built `6.18.60-lumenos-cma256` module is the patched build. Its source
commit/archive/patch hashes are pinned in `build/locks/kernel-sources.json`, and
`kernel-build.json` binds the compiled `extra/v4l2loopback.ko` digest to that
invocation. Use the selected build's manifest when verifying a later artifact;
a generic upstream version string or on-disk filename is not proof of what is
loaded. Enabling the prototypes additionally requires loaded-module provenance
and on-unit simultaneous-reader, reader stop/restart and producer-reconnect
verification. Patch presence alone does not close the other sampler findings.

On 2026-12-05, Claude reported a user-present test on the live unit (agent-mail
`20261205T212239-58beb3cc`): two simultaneous `v4l2-ctl --stream-mmap` readers
of `/dev/video10` both returned rc0 at30.00fps, with no reported busy/STREAMON/
not-negotiated/invalid errors, while camhub remained active. This closes the
basic simultaneous-reader unknown for that running instance. It does not by
itself establish reader stop/restart or producer-reconnect behavior, the loaded
binary's identity versus the new source-build artifact, or the sampler control/
format/freshness findings. No service gate was removed on the strength of it.

The condition paths are `/etc/lumenos/sensors/enable-motion-prototype` and
`/etc/lumenos/sensors/enable-als-windows-prototype`. Generic image validation
refuses these markers. Their presence is an explicit operator opt-in, **not**
technical qualification evidence; the integration does not create them.

Root-owned tmpfiles setup creates `/run/lumenos` (0755) for scalar JSON and
`/run/lumenos/capture` (0700) for private temporary captures. Both services use
that capture directory as TMPDIR, unlink frames after sampling, and publish JSON
by rename. Complete frames temporarily exist in RAM-backed `/run`; the scripts
do not publish, transmit or persist them in the root filesystem. SIGKILL/power
loss can bypass unlink; `/run` is cleared on reboot. Neither service owns shared
directory teardown, so stopping one does not remove the other's output.

- `/run/lumenos/light.json`: `ok`, timestamp, smoothed `level` (0..1), raw/EMA
  luma and measurement provenance. This is a relative luma signal, not lux.
  Default period5s, exposure700, gain128, 5x5 grid, settle0.25s and EMA0.4.
  The service briefly switches the shared sensor to manual exposure/gain for
  each sample, then restores auto: a visible exposure glitch can affect camera
  clients and motion readings. It rediscovers a camera that appears late and
  attempts restoration on setup/sample failure, SIGTERM, Python exit and the stop hook.
  Recovery is best effort; unresponsive hardware or SIGKILL can defeat it.
- `/run/lumenos/motion.json`: `ok`, timestamp, `motion`, held `awake`, changed
  cell count and `score_pct` (null when unavailable). The 32x24 grid subtracts
  median frame delta before testing per-cell change20; default threshold10%,
  period0.4s, awake hold30s using a monotonic clock. It never changes exposure controls. Motion is a
  heuristic, not proof of a person; median subtraction does not guarantee
  immunity to the light watcher's nonuniform exposure transitions.

Consumers must require `ok=true` and fresh timestamps, and ignore stopped/stale
or unavailable readings. No consumer currently changes brightness, blanks,
wakes or launches an application. Camera/control failures publish unavailable;
short frames are not accepted as a measurement. Scripts expose the existing
`ALS_*`/`MOT_*` environment knobs; configure them with systemd drop-ins, matching
width/height to camhub if its resolution changes.

Claude reported individual on-unit checks on 2026-12-05: lens cover changed the
locked-exposure light reading from about37% to1%; hand motion produced15–30%
changed cells against a3–5% resting floor. The integrated lifecycle changes and
both readers running with camera apps/GPU playback require target qualification:
check fresh/scoped JSON, late camera readiness, stop/restart auto-exposure
recovery, concurrent loopback readers, CPU/memory cost and false motion from
measurement windows. GPU/video work remains independent; no new CMA/timing,
Mesa, player or held installer-engine change is part of this feature.

Codex's independent source review (agent-mail lightsensor-20261205/codex-review)
also found still-open negotiated-format/stride, producer/frame-freshness and
sensor-node/control-ownership issues. The staged samplers still use repeated
v4l2-ctl/file capture rather than persistent validated mmap sampling; private
RAM placement and complete-length checks do not resolve those findings.
Unconditional ALS must wait for a camhub-owned control policy with bounded
windows/recovery and affected-frame tagging. Do not treat the partial lifecycle
fixes or prototype markers as closure of that design. The built kernel
does contain the pinned v4l2loopback0.13.2 + mirror patch; loaded-artifact identity
and the remaining reader lifecycle cases still need target verification.
