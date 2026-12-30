# Owner-only camera broker slice (e)

Source-only component. It is **not staged, enabled, advertised or qualified** by this change. There are no HTTP/agent/MCP routes here. The root integration adapter and the image integration are separate review work. No sensor, unit, remote host or camera device was used in host tests.

## Trust and lifecycle

The systemd-created `/run/lumenos-camera-broker` listener is STREAM, root:root0600, Accept=no. The service is a dedicated `DynamicUser=yes`, `User=lumenos-camera`, with no capabilities, only the video supplementary group for the loopback node's DAC access, no network, a closed device policy allowing only `/dev/video10 rw`, and writes limited to StateDirectory. `PrivateUsers=no` is deliberate: SO_PEERCRED uid0 means the real privileged platform peer, not a namespace mapping. It does not identify an executable. Units have no Install section and Restart=no; KillMode=control-group is the service-stop backstop.

The broker has no authority after restart. Only a root platform adapter may replace its short-lived authority snapshot. An HTTP body, app, agent, MCP request or service reply must never supply one. Snapshot boot, control generation, monotonic revision, owner session/epoch, grant digest/revision and privacy generation are checked; equal revision/different bytes and older revisions refuse. An equal replay does not extend expiry. A heartbeat needs a new revision and absolute expiry no more than five seconds ahead. Each camera lease remains separate (0.5–5 s); snapshot heartbeats do not renew it.

`open` allocates only. `start` does reservation, audit intent and only then spawns the fixed worker. One producer counts allocated/starting/active/stopping/uncertain states, with no takeover. The worker reads fixed UYVY1920x1080/30 from video10, rotates clockwise, and produces 540x960 JPEG8fps or baseline AVC15fps. Its actual source-buffer PTS and monotonic timestamp provide liveness; repeated/stale evidence is refused. Capture stops accepting packets exactly at its wall deadline, sends EOS, and has three seconds for finalization. Lease/privacy/owner/grant loss discards; owner Stop may publish a shorter clip. SIGTERM then SIGKILL after two seconds and reap are required. PID/PGID identity is held with waitid(WNOWAIT) until group cleanup/reap; cgroup leftovers are uncertain.

The watchdog never waits for audit, storage writes or fsync under the state lock. Bounded I/O jobs serialize writes; queue overflow stops the session. Pending data remains hidden from list/pin.open until retirement succeeds. Late cancellation discards it. Stop/revoke/erase fence first; storage and best-effort audit follow sensor retirement. A permanently blocked storage job may leave retiring/uncertain state, which blocks fresh acquisition rather than pretending cleanup succeeded.

Startup reads the actual service cgroup. If another process is present, the broker offers only uncertain status and leaves partials untouched. Otherwise it reconciles known `.part` files and a bounded commit journal. A completed faststart file can be recovered only through that journal/catalog binding; unknown published files refuse recovery. No grant/session/action authority is recovered from disk.

## Private root protocol

One request and reply per connection. Four-byte big-endian JSON-header length, header <=4096B, `payload_bytes`, then that many binary bytes. Each frame has one absolute0.5s read/write budget. Read payload <=64KiB, preview JPEG <=512KiB, entire frame <=520KiB. Malformed/truncated framing closes the connection, not its session. No fd is sent to a client. At most four client threads; root privacy must stop the unit if broker acknowledgement cannot be obtained.

Requests have no binary payload. Responses are `{ok:true,result:...,payload_bytes:N}` or `{ok:false,error:code,payload_bytes:0}`. Request headers also carry `payload_bytes:0` at framing level; `handle` receives it removed. Every op except bootstrap `status` requires current `broker_instance` (32 lower hex), including authority-reducing ops. No request carries a path, device, URL, GStreamer description, executable or shell command.

| Op | Exact fields beyond op/broker_instance |
| --- | --- |
| status | No fields for bootstrap, or session for a fenced session/history lookup |
| authority.replace | snapshot |
| prepare | action_id, kind(preview/capture), installation, owner_session_id, owner_epoch, seconds(null for preview), expires_ns |
| open | action_id, lease_s |
| start | session |
| renew | session, lease_s |
| stop | session; owner stop finalizes a shorter capture |
| abort | session; platform action failure discards, including its just-completed capture |
| transition | session, action_id, seconds; preview is retired before capture starts |
| preview.read | session, owner_session_id, owner_epoch, after(frame sequence) |
| list | installation, owner_session_id, owner_epoch; optional before(commit sequence) |
| pin.open | installation, capture_id, asset(clip/poster), owner_session_id, owner_epoch, request_id, request_expires_ns |
| read | installation, pin, offset, length<=65536, owner_session_id, owner_epoch |
| pin.close | pin |
| erase | installation, capture_id |
| revoke | installation |

IDs are 32lowerhex except owner session SHA256/digests(64hex) and boot UUID. Auth epoch is an opaque nonempty string<=128characters, matching control's current string form. Numeric identifiers/revisions are exact ints<=2^53-1; deadlines are absolute CLOCK_MONOTONIC ns<=int64max. Root issues `prepare.expires_ns` once (<=now+10s) and retains it for retries; old expiry never creates a fresh action after pruning. `pin.open` likewise has a root-issued request_id/absolute request expiry<=now+10s. Duplicate open reuses the existing pin without refreshing idle expiry. New root requests get new ids; none of these fields come from app/HTTP body data.

Snapshot exact shape:

```text
{boot,control_generation,revision,expires_ns,privacy_gen,camera_allowed,
 owners:{<session64>:<epoch-string>},
 grants:{<installation32>:{digest,revision,capabilities,exceptions,limits}}}
```

At most eight owners/grants and <=3600bytes of snapshot JSON. Capabilities are only camera:preview/camera:record, exceptions only camera-without-indicator. Record limits must contain recordMaxS<=20, clipsMax<=50, capturesMB<=256 and captureBytesMax<=24MiB; preview-only has empty limits. The adapter may project active sessions/pins plus requested app/owners, never silently truncate. Omission denies access but does not erase an idle app's recordings. Explicit revoke is required for actual revoke/update/uninstall cleanup. Included digest/revision changes also queue cleanup. If the bounded cleanup queue cannot accept every affected installation, the entire snapshot replacement is refused before authority, expiry or floors change; the root adapter retries after cleanup capacity is available. Captures bind the digest/revision, so a newer grant cannot read old captures if cleanup has not completed. If an app was omitted from the focused snapshot before its grant changed, the broker intentionally does not infer a historical update from the later reappearance: the root update/uninstall adapter must explicitly revoke that installation to delete its retained files. A focus omission with the same grant never authorizes deletion. A genuine control-generation change fences everything; retired generations cannot be replayed.

`capture_ready` is true only while capture is active and at least one newly encoded AU has been written. A play-then-record adapter opens/starts capture, waits for that field, re-checks binding and then commits play. On either-side failure call abort, not ordinary Stop. A late abort/stop for A does not stop unrelated B. Session/history retention is bounded32; the root custodian also retains the exact capture id for any delayed cleanup.

Preview returns only a fresh sequence newer than `after`, to the starting owner session. Root HTTP integration enforces one preview stream per session, sends no-store/nosniff/CSP before prepare, and closes on invalidation/disconnect. List is paginated, max8 rows and next_before, to fit framing. Pins are at most2/installation and4/device, expire after10sidle checked before read renews, and never leave the broker. Retained delivery needs a fresh owner/current record grant but ignores acquisition privacy gate, so camera Block does not hide old clips. Invalidation denies reads before closing pins; a blocked in-flight read stays charged until its broker-owned fd can close and its result is refused.

## Storage and publishing

Only broker-owned writes reach disk. AVC appsink output is stored through a pre-write counting writer; a small fixed-profile MP4 builder writes ftyp/moov before mdat (faststart), preserving packet timing and no B-frame composition offsets. It has no app-upload path. Outer structure is validated and all final data/renames/directories are fsynced before publication. Tests additionally check real generated baseline packets with an independent ffprobe.

Reservation is `2*captureBytesMax +256KiB poster +4096B commit journal`, before audit/worker. Device capture cap512MiB, free reserve256MiB. Partials, finalization scratch, posters and pinned tombstones count. Oldest commit sequence rolls off; pinned rows leave clip count but remain byte-charged until unlink and final fd close. No fd is exported; delete/revoke can end delivery. Metadata I/O has a separate lock from pin expiry so a stalled catalog fsync cannot retain a sensor lease or prevent idle-pin denial.

No raw state path is returned. Audit is metadata only, bounded log rotation. Intent failure refuses start; cleanup attempts audit only after cleanup and never gates it. Auxiliary journal-cleanup debt is exposed in status rather than pretending a durable published capture failed.

## Qualification and integration gates

No untyped marker can qualify the component. `/usr/share/lumenos/camera-broker/qualification.json` must be a root-owned, nonwritable regular image file. Exact schema1 fields: component=lumenos-camera-broker, source_commit40hex matching the booted root-owned slot manifest, kernel_release and kernel_version matching uname, caps exactly `qualification.CAPS`, files containing the current SHA256 of every `qualification.FILES` module, units containing both installed unit hashes, checks containing every fixed `qualification.CHECKS` name with value true, and evidence_sha256. Missing file, changed payload/unit, known unit-specific, dash-prefix or type-wide service.d/socket.d override in /etc, /run, /usr/local/lib, /usr/lib or /lib systemd system-unit roots, wrong source/caps/kernel or any missing check refuses. These are static image payload/unit-file checks, **not attestation of the effective systemd policy**. Runtime/transient properties and manager policy still require the actual-unit evidence gate; a hashed /etc unit alone does not prove effective sandbox settings. No receipt is supplied by this branch.

Before staging/enabling:

- Root integration must wire the modules, units and root-only adapter, plus mandatory source pins. It must add the broker to camera privacy stop policy while keeping retained-delivery authority distinct from sensor-active state.
- Image needs python3-gi/GStreamer introspection and x264enc (plugins-ugly), plus the fixed source/conversion/JPEG plugins; this branch does not change shared package lists.
- DynamicUser storage backing `/var/lib/private/lumenos-camera` must persist across A/B. Do not overlay the public symlink location as a directory mountpoint: systemd needs to create it. The explicit DynamicUser mapping persists only that private backing; init protects both private parents and the backing layer/work as root0700, keeps the existing upper owner, and the offline userdata preparer verifies root0700 modes on readback. The public symlink location is never overlaid. Host fixtures exercise the exact init permission helper; actual-unit lifecycle/idmap tests remain unqualified. No broad private-directory persistence or per-slot exemption is used.
- Actual unit socket/peer/DynamicUser/backing tests, video10 O_RDWR/S_FMT isolation from camhub, frame readiness, rotation, effective systemd properties, TasksMax=24, resource-syscall restrictions and the no-HOME GStreamer registry against the 3 s readiness window, CPU/memory under load, time/byte caps, group stop and privacy/revoke/download behavior need real-image and hardware qualification before a receipt is minted. No host test proves those.
- Camera capabilities and owner routes remain unadvertised until slice(f), authority integration and qualification are accepted. This source does not authorize any device action.
