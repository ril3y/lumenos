# GC520 product player service design

## Default-on slice (built; not hardware qualified)

The image now ships GC520 video **on by default with a Hantro fallback**:

- `lumenos-gc520-session` (root; bound to `lumenos-compositor.service`) is the
  trusted controller. After each compositor generation becomes READY, it re-checks
  the user-written status record against kernel state: this boot, the /proc start
  ticks, the Weston exe, real and effective uid 1000, membership of the
  `lumenos-compositor.service` cgroup, and the compositor socket's owner. It then
  durably writes `/run/lumenos/gc520/session` in the exact
  `gp_parse_session` format. Stopping the compositor removes the receipt.
- Both enable markers are shipped: `/etc/lumenos/gc520/enable-player-prototype`
  and `/etc/lumenos/media/enable-player-prototype`, each root-owned 0644
  containing `enabled\n`.
- `lumenos-media` (mirror user; `/run/lumenos-media/control`, SO_PEERCRED
  uid 1000/0) plays only assets in the root-owned registry
  `/etc/lumenos/media/assets.json`, which ships empty. It runs one playback at a
  time and tries GC520 first. It falls back to `lumenos-media-play` only after
  one of the player's two exact pre-GPU refusals (exit 2: authorization, input),
  or after exit 1 with an explicit clean report (`uncertain:false`,
  `cleanup_error:0`, `software_restored:true`, `presented:0`). Anything not
  proven clean (exit 3, uncertain, a missing report, a cleanup error, a signal
  death, an unknown exit, a forced fallback kill, or a player still alive at
  manager shutdown) **quarantines all media until reboot**. The GC520 producer
  and the fallback share the Hantro decoder, exporter, CMA/DMA-BUF and Weston
  paths, so neither can be proven quiescent. The marker survives manager
  restarts (RuntimeDirectoryPreserve), and there is no clear operation.
- `lumenos-web` exposes `POST /api/media/{start,stop}` and `GET
  /api/media/status`. These need the exact page origin, `X-LumenOS-Request: 1`
  and JSON, and accept registered asset ids only. The UI control comes with a
  later lumenos-ui release.
- `check-image-profile.py media_activation()` makes this all-or-nothing: markers,
  controller, manager, registry and enabled units together, or none of them.

Still open: looping, URI sources, the UI control, and watched on-glass
qualification of both paths. Everything below is the original design.

# Original design (offline proposal)

The 0.1.0 component supplies a versioned transport library and a disabled local-file player prototype. It installs no service, enable marker, session receipt, media, or UI launch hook. The historical cadence artifact, with the debug camera reader stopped, presented 300 measured frames with 299 consecutive vblank intervals near 60 Hz. That result applies to the historical binary and workload. It does not qualify this new library/player, the new image, overlays, camera coexistence, loops, arbitrary media, or a sustained session. CMA allocation warnings in that run remain a qualification gap. The image's existing CMA256 profile must be tested after installation; changing the image is not evidence about the legacy running kernel.

## Initial supported media and future source interface

The prototype takes one `--file /absolute/path` regular AnnexB H.264 file, bounded to 64 MiB, read from a retained no-follow descriptor. It manually loads the pinned GStreamer parser and stateless V4L2 codec plugins, selects G1 `/dev/video1`, and accepts only progressive 1080x1920 visible NV12 with the qualified 1088-byte pitches, one linear DMA-BUF memory, two planes, the qualified crop, explicit BT601 limited range, square pixels, and parsed 60/1 frame rate. Unknown color range, a different modifier, dimensions, interlace, frame rate, or plane storage declines before GPU submission. No source CPU readback or oracle is in the product player. Natural EOS stops and restores. This is a newly projected adapter and must be qualified with the exact installed bytes; the historical fixture pipeline used a different, explicit-AU producer.

The service should initially expose registered local asset IDs. A broker resolves each ID to an opened, bounded regular file and records its immutable identity and format metadata. A subsequent URI feature belongs in this broker: allowlisted HTTPS origins, download/time/size limits, redirects revalidated, no credentials in logs or command lines, and completed assets cached atomically before playback. The renderer should never receive shell commands, user-supplied environment variables, arbitrary DMA-BUF descriptor numbers, or unvalidated network responses. Containers, streaming downloads, audio/A-V synchronization, seek, variable frame rate, landscape, BT709 and full range are additional work, not implied support.

The whole-file in-memory prototype is deliberately bounded. A production demux/parser provider can feed a bounded queue of timestamped access units; it needs its own source ordering, allocation negotiation, cancellation, and decoder-pool lifetime tests. A parser must establish frame timing from the stream; it must not relabel a 30 fps source as 60 fps.

## Manager, UI bridge and IPC

Propose a mirror-user systemd service controlled through a local AF_UNIX socket with peer credentials and a bounded structured protocol. Requests are `start {request_id, asset_id, loop}`, `stop {request_id, playback_id}` and `status`. One playback owns the output role at a time. Responses distinguish accepted, starting, playing, stopping, stopped, unsupported, failed and indeterminate. Idempotent stop and request IDs prevent double launch; replacement waits for complete retirement of the previous playback. No D-Bus or HTTP service is implemented by item A.

The existing native UI bridge, not browser JavaScript invoking a process, should translate authenticated UI actions. Its HTTP surface needs a session token, same-origin checks, a narrow asset registry, fixed operation names and no command interpolation. A video surface overlays Cog through a normal fullscreen xdg role; HTML/CSS does not acquire native DMA-BUF or KMS ownership.

A future trusted controller provisions `/run/lumenos/gc520/session` from the actual kiosk compositor's UID, peer PID and `/proc` start ticks, after checking its service invocation, configuration and socket. It must remove stale receipts on owner turnover and refuse playback when another display workflow owns the panel. The 0.1.0 CLI additionally requires root-owned, non-writable `/etc/lumenos/gc520/enable-player-prototype` containing `enabled\n`; both files are absent in a generic image. The receipt is authorization by the trusted host controller, not proof of user attention or hardware correctness. It has no fixed historical Weston PID. The CLI checks SO_PEERCRED and generation against the receipt, plus registry/output/capability gates. The manager must monitor the owner generation throughout playback and use normal client stop on a change. Do not install an unattended receipt writer or an enable-by-default unit in this patch.

The manager should supply a small clean environment and launch the static versioned launcher. That launcher selects its matching private library prefix without a global loader configuration or inherited graphics overrides. Scope permissions to existing render and video groups and the current user Wayland socket. No DRM master, seat transfer, compositor restart, camera raw-device access, or root player is required. Startup failures and normal stop must leave Cog's processes and parent Weston alone.

## Ownership, presentation and restoration

The library has one render namespace, two persistent imported mxsfb targets, one pending decoded source lease and at most one job in flight. It prefetches and validates the next source while the target is still a consumer buffer. It submits only after that target's actual `wl_buffer.release`. A known successful fence permits source import/sample retirement. Mark the target as consumed before uncertain wire submission; only an actual release for that generation permits reuse. Unknown submit or fence state retains all participating allocations, imports and producer leases. Never infer retirement from a timer or a Wayland sync.

For normal EOS, stop and recoverable errors, the client must follow the measured order: attach NULL and commit, sync; destroy its own xdg_toplevel, xdg_surface and wl_surface while retaining wl_buffer proxies and storage; sync; wait for every outstanding real buffer release; destroy those buffer proxies; final sync; close GPU imports, target exporter allocations and producer graph. Release-before-role-destruction failed historically. After role destruction, Weston kiosk-shell can reactivate the existing Cog view. A final sync establishes client protocol completion, not an observer's proof that the UI looks correct. Report software restoration separately from observer confirmation.

A bounded shutdown timer is a failure bound, not safe reuse permission. On lost compositor connection, missing release, uncertain GPU work or failed decoder NULL transition: retain state, report indeterminate, terminate only under the manager's explicit recovery policy, and prohibit automatic retry, reset or replay. Kernel close-time retirement can remain asynchronous. A watchdog must not claim it can kill a blocked driver call or prove a GPU is idle. The initial manager should require a reviewed fresh decision before restarting after indeterminate failure.

Presentation feedback should report presented/discarded, ZERO_COPY versus compositor composition, hardware sequence gaps and aggregate cadence. Missing ZERO_COPY must be classified honestly; the 0.1.0 fixed-path prototype currently declines it. A missed vblank is recorded rather than relabeled as a 60 fps pass. GPU submit-to-known-fence latency is a host observation, not isolated GPU execution time.

## Looping requires a producer-epoch change

The current ABI treats EOS as terminal and requires strictly increasing PTS/generations within one producer instance. It does not implement `--loop`. Restarting the current CLI for every loop would destroy and recreate the fullscreen role, exposing Cog and adding gaps. A future loop provider should keep the role and last consumer buffer while restarting or seeking its decoder, preserve consumer leases, advance a monotonic playback epoch, and explicitly map each new source timestamp into the playback timeline. Independent epochs prevent recycled DMA-BUF storage or reset PTS from masquerading as old frames. Pool replacement must not reclaim samples still referenced by GPU imports. Peak CMA usage during pool turnover, cancellation during seek, corrupt EOS, stop while waiting for output and repeated long loops all require tests. No release, source identity or epoch check may be relaxed to hide a loop boundary.

## Camera and CV coexistence budget

The historical A/B found 4 missed intervals out of 299 with the co-tenant debug ffmpeg camera reader running (about 59.21 Hz), and zero of 299 with it stopped (about 60.0004 Hz). GPU host-fence tails and client event-delivery tails both improved. This demonstrates workload sensitivity; it does not isolate CPU contention, DRAM contention, camera I/O or GPU execution as the sole cause. The camera is a product feature, so stopping it permanently is not a coexistence design.

Before service enablement, measure native camera capture/analysis with bounded queue depth, analysis cadence, frame size and copies, then test a representative video workload simultaneously. Prefer a shared native capture producer over a second full ffmpeg reader. Define acceptable video misses, maximum CV age, CPU time and memory peaks jointly. CPUWeight, affinity and reduced analysis cadence are candidates to measure, not qualified defaults. Do not silently change Weston repaint-window, clock/governor, scheduler policy, SCHED_FIFO or global GL profile. With two targets and the default 7 ms repaint window, the post-vblank commit budget is roughly 9.67 ms; measured fence and event tails can consume that margin. A third target needs actual CMA headroom and fragmentation evidence, even on CMA256.

## Review and qualification sequence

Item A builds and statically audits only. Review the new source projection and build receipts; install it in a test image without enabling the prototype. Under a separately authorized watched session, first test pre-submit declines and shutdown/disconnect ownership, then exact decoded pixels and loop-free visible playback using the installed component. Measure sustained cadence, all presentations, misses/discards, source reuse, CMA phases and kernel fault/allocation logs. Repeat with real camera/CV and overlays, and verify restored, responsive Cog after EOS, user stop and each safe failure path. A new service/URI/loop implementation receives its own artifact review and qualification. Historical short video-only cadence is evidence for feasibility, not product readiness.
