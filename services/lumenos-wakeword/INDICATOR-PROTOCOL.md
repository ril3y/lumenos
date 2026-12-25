# Wake word ↔ control: local indicator/notify adapter protocol

Status: 2026-12-24, after code-lulu's HOLD review of control 6642687 / daemon cf03a9e / UI c7b6767
(mirror-notes/voice-first-class-contract.md section 7). The client is
`lumenos_wakeword/indicator.py`; the control side is `services/lumenos-control/server/indicator.py`
(see "Control side" at the end). Without the adapter (control not running, or an image without it):
- collection mode and the `record`/`background` sample tools **refuse to start** (exit 3, with
  a clear error). The microphone is never opened for them.
- normal listening refuses too (`indicator.required_for_listening` defaults to true; `false`
  is a development-only attended bypass).

## Why this exists

A toast is not a microphone indicator. Toasts can be log-only, can lack a key, can be evicted
by the three-toast limit, can expire, and can be invisible while the screen sleeps. A
successful POST proves none of the things an indicator must guarantee. Recording beyond the
in-memory wake pipeline therefore needs a **lease** on a platform-owned indicator that
control guarantees is shown.

## Transport and authentication

- AF_UNIX stream socket, default `/run/lumenos-indicator/wakeword.sock` (`indicator.socket`).
  Control creates it with mode 0660, owned `lumenos-control:lumenos-wakeword`. The directory
  must be traversable by the wake-word service user. It is a separate listener from
  `kiosk.sock` and has no network exposure.
- **Server checks:** `SO_PEERCRED` uid == the `lumenos-wakeword` system uid. Anything else is
  refused. This grant is only Wake-word toasts and mic leases. It is not owner authority,
  not the kiosk principal, and not a general `cards:write` grant.
- **Client checks:** `SO_PEERCRED` uid == `indicator.peer_user` (default `lumenos-control`).
  A socket planted by anyone else is not trusted.
- One connection per request. One JSON line in and one JSON line out, each ≤ 4096 bytes,
  UTF-8, no duplicate keys. The client gives up after 2 s.
- The service sandbox (`ProtectSystem=strict`) does not prevent connecting: Linux applies
  read-only mounts only to regular files, directories and symlinks, not to sockets.

## Requests

Every request carries `"schema": 1` and `op`.

| op | request | success reply |
|---|---|---|
| `lease` | `{"schema":1,"op":"lease","kind":"mic-recording"\|"mic-listening","ttl_s":5..120}` | `{"ok":true,"lease_id":"<opaque ≤64>","ttl_s":N}` |
| `renew` | `{"schema":1,"op":"renew","lease_id":"…","ttl_s":N}` | `{"ok":true,"lease_id":"…","ttl_s":N}` |
| `release` | `{"schema":1,"op":"release","lease_id":"…"}` | `{"ok":true}` (idempotent) |
| `toast` | `{"schema":1,"op":"toast","slot":"status"\|"prompt","text":"≤200 chars","level":"info"\|"warning","ttl_s":5..30}` | `{"ok":true}` |
| `voice` | `{"schema":1,"op":"voice","state":"wake"\|"listening"\|"thinking"\|"answered"\|"error"\|"idle","request_id":"16 hex","level":0..1 (listening only, optional),"text":"≤200 chars, optional","ttl_s":1..90}` | `{"ok":true,"visible":true\|false}` |

The lease/renew grant is `min(requested, 4)` seconds: a short grant binds capture to renderer
liveness (the requested `ttl_s` is only an upper bound).

Failure: `{"ok":false,"error":"<code>"}`. Codes: `indicator_unavailable`,
`indicator_not_visible`, `lease_unknown`, `lease_expired`, `invalid`, `rate_limited`,
`stale_request` (voice: a superseded or out-of-order request).

## What `{"ok":true}` on `lease`/`renew` must mean (control's guarantee)

- The indicator is visible now and stays visible until `ttl_s` after the reply. It is drawn
  by the platform, not as agent content, above all agent cards and toasts. It cannot be
  dismissed or evicted, and no other publisher can clear it.
- `mic-recording` (collection, sample tools) and `mic-listening` (normal wake-word listening)
  are visually distinct. The exact look belongs to the face/UI owners.
- If control cannot guarantee that, for example because the renderer heartbeat is stale or
  the kiosk is gone, it **must** answer `ok:false` (`indicator_not_visible`).
- **Screen off, asleep or unknown (decided, contract 7.2).** No trusted, fresh, known-awake
  display means no visible glyph, so BOTH kinds are refused (`indicator_not_visible`) and every
  live lease is revoked as soon as control sees it. The display's fail-awake availability rule is
  not microphone consent. "Hey lumen" therefore listens only while the panel is lit.
- **Bound to renderer liveness (contract 7.3).** The grant is at most 4 s. Control revokes
  every lease when the renderer reports the glyph hidden or stops confirming it for 2 s; a
  revoked lease's renew is `indicator_not_visible`. An expired or revoked lease keeps the glyph
  in the feed until its grant expiry + 3.5 s (the client's capture-stop grace).
- The lease ends at expiry, on `release`, or when the client's connection pattern stops
  (no renew). After that the indicator goes away (unless another lease holds it).

## Client behaviour (implemented)

- Acquire the lease **before** opening the microphone, the spool or any capture process.
  No lease means refuse (data tool exit 3; collect mode exit 3). Normal listening exits 3 only
  when the adapter itself is missing or broken; when control refuses or revokes the
  mic-listening lease because the glyph cannot be shown (`indicator_not_visible`, a revoked
  renew), the daemon stops capture, waits 3 s and re-arms with a NEW lease and a NEW capture.
- The **granted** `ttl_s` (strict integer, 1..requested, ≤120) drives everything: expiry is
  computed from a clock reading taken before the request was sent, and renewal runs every
  granted/3. A renew reply must carry the same `lease_id` and a valid grant.
- Replies are validated strictly: exactly one JSON line, no duplicate keys, no trailing bytes,
  only the fields above for the op (`{"ok":false,"error":…}` for failures). One monotonic
  deadline (2 s) covers connect, send and every read; at zero remaining the request fails.
- The first failed or invalid renew, or the local expiry passing, makes the lease invalid
  immediately and **stops capture** in every mode (listening, collect, sample tools): the
  capture child is terminated and reaped (SIGTERM, 1 s, SIGKILL, 2 s) from the lease thread,
  and the reader, which polls every 100 ms, also stops. The process exits 3.
- Loss is terminal. An independent expiry watchdog fires loss even while a renew request is
  blocked, and a renew reply that arrives after the previous deadline (or after loss/release)
  is discarded and loses the lease: it never revives it. A new lease is a fresh `lease`
  request, and capture restarts only through the normal start path. A grant already expired
  when its reply arrives is refused and released.
- Each loss callback runs exactly once: one registered after loss runs immediately, and
  `release` stops capture before telling the adapter to drop the indicator.
- `release` on shutdown, best effort.

## Voice modal (`voice`, voice-first-class-contract.md sections 2 and 7)

- `{"ok":true,"visible":true}` only while the display is trusted, fresh and known awake AND the
  renderer's latest ACK (≤2 s old) shows exactly this voice seq: the modal for
  wake/listening/thinking/error, or no modal for answered/idle. A change waits up to 1.5 s; a
  keep-alive (same state, request and text) uses the same predicate without waiting. Anything
  else (`visible:false`, `indicator_not_visible`, `stale_request`, `invalid`, `rate_limited`, a bad
  reply, a timeout) the client treats as **not visible**.
- Ordering: only `wake` admits a request, and only a new request_id. Non-wake states of a request
  that is not current, a wake of a retired id and backwards moves are `stale_request`; `idle` of
  anything but the current request is a no-op. The daemon also drops every queued state,
  heartbeat, level and bridge outcome of a superseded session before it reaches the socket.
- On `wake` not visible the daemon plays no sound, drops the audio it buffered since detection
  and sends nothing. The wake sound (the image's `/usr/share/lumenos/media/chime.wav`, the
  attributed CC-BY-3.0 freedesktop "complete" sound; never synthesized) plays only after `wake`
  returned visible, through a bounded `aplay` (duration + 1 s, then SIGTERM, SIGKILL after 0.5 s,
  reaped). While it plays the daemon re-confirms `listening` every 0.25 s; a refusal, any other
  state, a newer wake, lease loss, service stop or voice disable stops it first.
- `level` updates come at most 10 per second; control may coalesce. `ttl_s` is a dead-man: with
  no update by then, control clears the modal. The daemon re-sends the current state before a
  third of `ttl_s` has passed (wake/listening: start wait + max length + 5 s; thinking 30 s;
  answered 5 s; error 6 s; idle 2 s).
- `text`: the transcript (`answered`, when the bridge returned one) or a short message
  (`error`). Plain single-line text, ≤200 characters.

## Toasts

Ordinary feedback ("Listening…", "Thinking…", bridge errors) goes through `op:"toast"` when
`notify.backend` is `"local"`. Toasts are best effort and never block audio. The
`https-transitional` backend (Display API `POST /v1/notify` with a `cards:write` key) stays
only for attended bring-up. Its `notify.url` is not verified to be this Mirror, so it is
**not** a guaranteed-local path, and it is never used as the microphone indicator.

## Control side (implemented 2026-12-24, `services/lumenos-control/server/indicator.py`; review fixes, contract section 7)

- Listener: `/run/lumenos-indicator/wakeword.sock`, bound by lumenos-control inside the tmpfiles
  directory `d /run/lumenos-indicator 2750 lumenos-control lumenos-wakeword` (setgid, so the
  socket is `0660 lumenos-control:lumenos-wakeword` with no group membership). Peer uid must be
  `lumenos-wakeword`; any other peer is closed with no reply. If the user or directory is
  missing, control runs without the adapter and the daemon refuses to listen (exit 3).
- Strict lines: exactly one `\n`, ≤4096 B, UTF-8, no duplicate keys, no NaN/Infinity,
  `schema` the integer 1, exact field set per op. Malformed → `{"ok":false,"error":"invalid"}`.
  All ops share a 40-burst/20-per-s budget (`rate_limited`); toasts 6-burst/1 per 2 s.
- Renderer ACK (kiosk principal, `POST /ack`): `{"indicator_seq":int,"voice_seq":int,
  "indicator":"shown"|"cleared"|"hidden","voice":"shown"|"cleared"|"hidden"}`: what is on glass
  now, per surface (`cleared` = that seq's state has no glyph/modal and none is drawn; `hidden` =
  anything else: hidden page, display asleep per the renderer, stale feed, the renderer's 4 s
  error hold having closed the modal, not painted yet). The old `visible` boolean is refused.
- Known awake (both kinds, every renew, every positive voice reply): `/run/lumenos/ui/state.json`
  (lumenos-ui-state, every 2 s) is a regular non-symlink file owned by root or mirror, not
  group/world writable, ≤16 KiB; `ts` within -2..10 s of the wall clock AND changed within the
  last 10 s of control's monotonic clock; `awake:true`; `policyStatus:"shared-policy"`;
  `backlightMode` `full|quiet`. Anything else (missing, stale, untrusted, the UI worker's
  fail-awake without the shared policy, off) is NOT awake. Re-read at most every 0.5 s.
- `lease`: not awake → `indicator_not_visible`, nothing published. Otherwise the kind is
  published and control waits ≤1.5 s for a fresh (≤2 s) `indicator:"shown"` ACK of the current
  indicator seq. Grant: `min(ttl_s, 4)`. `renew`: the row must be live and not revoked, awake,
  and a fresh shown ACK within ≤1 s; grant again `min(ttl_s, 4)` from now. `renew` of an
  expired lease → `lease_expired`, unknown → `lease_unknown`, revoked → `indicator_not_visible`.
  At most 4 lease rows (`indicator_unavailable`). Both kinds held → the feed shows
  `mic-recording`.
- Revocation, by a 0.25 s sweep task and on every op/feed/ACK: not awake (also clears the voice
  state and retires its request); a fresh ACK with `indicator:"hidden"` (for leases created
  before it); no `shown` ACK of the then-current seq for >2 s (confirmed leases). An expired or
  revoked lease keeps the glyph in the feed until grant expiry + 3.5 s (client stop: SIGTERM,
  1 s, SIGKILL, 2 s); `release` removes it at once.
- `toast`: published as a `notify` toast, publisher `wakeword`, ids `wakeword-status` /
  `wakeword-prompt` (replace in place, normal three-toast lane).

### `voice` op

```
{"schema":1,"op":"voice","state":"wake"|"listening"|"thinking"|"answered"|"error"|"idle",
 "request_id":"16 lowercase hex","ttl_s":1..90,
 "level":0..1 (only with state listening, optional),"text":"≤200 printable, one line, optional"}
-> {"ok":true,"visible":true|false}
   or {"ok":false,"error":"invalid"|"rate_limited"|"stale_request"|"indicator_not_visible"}
```
- `visible:true` ⇔ known awake AND a fresh ACK of exactly this voice seq with `voice:"shown"`
  (wake/listening/thinking/error) or `voice:"cleared"` (answered/idle) AND the current indicator
  seq applied (`shown` if a kind is held, else `cleared`). A change waits ≤1.5 s for it; the
  state stays published either way. Play the wake sound only after `visible:true`.
- Ordering: a `wake` with a request_id that is neither current nor retired admits a new request
  (not awake → `indicator_not_visible`, not published) and retires the previous one. Non-wake
  states of any other request, a wake of a retired id, a backwards move (wake → listening →
  thinking → answered|error) or a change after a final state → `stale_request`, nothing
  changes. `idle` of the current request clears and retires it; of anything else it is a no-op
  `{"ok":true,"visible":false}`. Retired ids: the last 64.
- The same (state, request_id, text) again is a keep-alive/level update: no new seq, no wait,
  the SAME predicate (never an early `visible:true`). Levels are coalesced into the feed at most
  every 100 ms.
- `ttl_s` is a dead man: without an update the voice state returns to idle at expiry (retired).
- Owner status keeps only the last wake time and the last result (`answered`, `error`, or
  `expired` for a dead-man/asleep clear); never the text.
