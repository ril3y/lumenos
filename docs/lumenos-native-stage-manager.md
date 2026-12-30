# Native stage manager (engineering implementation)

The paired manager implements the native stage protocol, but production starts remain refused with
`app_stage_unavailable`. The manager's authority and restoration providers are intentionally unwired.
An app-supplied `ready` flag, a local `StagePermit` object, or a player progress record is not owner
authority. The later Indicator/owner integration must implement the credentialled privileged boundary,
one-shot action binding and fresh renderer paint barrier before providing either callback.

The existing single-asset playback API remains unchanged. New app-stage playback never falls back to
an unverified path or another player.

## Boundary

The privileged platform sends `stage-start` with exact keys:

```json
{"op":"stage-start","request_id":"app-<32 hex>","video":{"asset_id":"app_boo_face","sha256":"<64 hex>"},"audio":null,"overlay":null,"authority":"<32 hex>","lease_s":3}
```

Audio and overlay, when present, use the same `{asset_id,sha256}` shape. All assets must belong to the
same installation and have the right purpose in the root-owned registry. The authority provider must
validate the entire request against the platform action and return the accepted configuration; caller
JSON cannot supply the native boot, generation, epoch, held kind or hard deadlines. Start, overlay and
native renew are uid-0 platform operations. Stop remains an authority-reducing operation.

The manager verifies each admitted hash while copying the actual bytes into sealed memfds. Video is
bounded to 64 MiB, audio to 16 MiB, and the app overlay is exactly 1080×1920×4 bytes. The atlas is fixed at
`/usr/share/lumenos/gc520/indicator-atlas.argb`; the manager verifies it against the adjacent root-owned
`indicator-atlas.json`, never a caller-selected hash or path. Atlas bytes are exactly 1088640. Missing,
symlinked, writable or mismatching inputs are refused before a child starts.

Before spawning video the manager fsyncs the active-run latch and its directory. A manager restart
with that latch quarantines playback until reboot: losing a process is not proof of native cleanup.
Video inherits only video, config, atlas and optional overlay fds. Audio inherits only its WAV fd and
starts after the first fresh matching presentation tag. No audio starts after startup/lease expiry.

## Progress, stop and restoration

`stage_run.py` implements the agreed fd-only `--stage-v1` protocol: 512-byte records, a 4096-byte receive
buffer, bounded rate and counters, immutable per-buffer tags, and presentation timestamps measured in
the common monotonic clock. It rejects bad schemas, bindings, sequence/counter regressions, unexpected
terminal ordering and incomplete output. A queued old-tag buffer is not relabelled: it cannot renew the
current kind, but the new tag may arrive inside the existing lease and deadline.

`status.last_presented` has exact fields `{run,instance,own_epoch,pseq,pts_ns,ind_seq,state}`; total
presentations are separate statistics under `status.stage.presented`. Native renew requires fresh
current-kind proof. Neither retries, duplicates nor glyph changes extend the hard deadline or restart
the one-time startup allowance.

Video exit ends audio. Audio may end before video. Stop signals both children without waiting on a
command pipe; escalation after the grace period is never native cleanup proof. Both stage children
have race-checked parent-death SIGTERM. The manager is one selector loop and creates no threads; native
spawning refuses if kernel thread count is not one, because the Python pre-exec setup is unsafe in a
threaded process. Stage executables must not be setuid/setgid or have file capabilities, which could
clear the parent-death setting on exec. No credential changes occur in these child launches.

The same parent-death setup applies to the existing sealed `app_` audio-only child. Its stdin is
DEVNULL, so a manager crash otherwise leaves no pipe-EOF stop signal. Demo/non-app launches are
unchanged. Threaded or credential-changing app-audio launches refuse before spawn rather than run
without the death signal. The active latch still quarantines a manager restart; child death alone is
not a substitute for the playback/custody outcome.

The player needs a positive `retired` record and a clean exit family before the pair is natively
retired. Audio must also be reaped and all input fds closed. This enters `restoring`, not `idle`.
The separate trusted restoration callback must prove Cog active and a fresh matching paint epoch.
Boolean success, old binding or stale paint proof cannot release the output. A missing barrier times
out into persistent quarantine. These callbacks are not a substitute for cross-process authentication;
their production integration is a separate review gate.

## Bottom button

`lumenos-media-localstop.socket` is a systemd-owned root:input 0660 `SOCK_SEQPACKET` listener directly at
`/run/lumenos-media-local-stop`. The manager takes only the named inherited listener, verifies its type,
path, owner, group and mode, and checks the primary peer gid with `SO_PEERCRED`. The sole accepted packet
is `S`. Ancillary fds are closed and refused. It stops only the manager's current `app_` run; image/demo
playback is untouched. Systemd retains its listener across manager restart.

`mirror-buttond` sends this packet on KEY_PROG1 press without blocking or gaining privileges. It remains
`nobody:input` with NoNewPrivileges. Because OS images may reuse a kernel dist, every image construction
path rebuilds this userland helper from current pinned source using `prepare-button.py`; it no longer
copies a stale helper from the kernel archive. The installed receipt records source, compiler, binary
and dependencies; the target binary is not executed by the builder.

Host tests cover protocol failures, backpressure, old-buffer/new-command races, lifetime expiry,
paired retirement, inherited sealed fds, parent death, local-stop packets and image packaging. They do
not qualify GPU scanout or target service credentials. Real-image socket/peer/button smoke, owner and
paint-epoch integration, and the on-glass 60 fps / 600+ frame concurrent-load gate remain required.
