# Wake word ↔ control: local indicator/notify adapter protocol (draft for code-lulu)

Status: 2026-12-24. The client is `lumenos_wakeword/indicator.py`; the control side is built (see "Control side" at the end). Without the adapter
(control not running, or an image without it):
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
| `voice` | `{"schema":1,"op":"voice","state":"wake"\|"listening"\|"thinking"\|"answered"\|"error"\|"idle","request_id":"16 hex","level":0..1 (listening only, optional),"text":"≤200 chars, optional","ttl_s":1..90}` | `{"ok":true,"visible":true}` |

Failure: `{"ok":false,"error":"<code>"}`. Codes: `indicator_unavailable`,
`indicator_not_visible`, `lease_unknown`, `lease_expired`, `invalid`, `rate_limited`.

## What `{"ok":true}` on `lease`/`renew` must mean (control's guarantee)

- The indicator is visible now and stays visible until `ttl_s` after the reply. It is drawn
  by the platform, not as agent content, above all agent cards and toasts. It cannot be
  dismissed or evicted, and no other publisher can clear it.
- `mic-recording` (collection, sample tools) and `mic-listening` (normal wake-word listening)
  are visually distinct. The exact look belongs to the face/UI owners.
- If control cannot guarantee that, for example because the renderer heartbeat is stale or
  the kiosk is gone, it **must** answer `ok:false` (`indicator_not_visible`).
- **Screen off or asleep (decision needed, Riley/code-lulu).** Proposal: while a
  `mic-recording` lease is held, the backlight never goes fully off; it holds at least the
  quiet level, so the indicator stays visible. For `mic-listening`, either do the same or
  accept the LED/none. Until this is decided, the adapter should refuse `mic-recording`
  while the screen is off rather than claim a visible indicator.
- The lease ends at expiry, on `release`, or when the client's connection pattern stops
  (no renew). After that the indicator goes away (unless another lease holds it).

## Client behaviour (implemented)

- Acquire the lease **before** opening the microphone, the spool or any capture process.
  No lease means refuse (daemon exit 3, data tool exit 3).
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

## Voice modal (`voice`, voice-first-class-contract.md section 2)

- `{"ok":true,"visible":true}` only once the renderer has ACKed this exact state and
  `request_id` (control waits up to 1.5 s for it). Anything else (`indicator_not_visible`,
  `invalid`, `rate_limited`, `visible:false`, a bad reply, a timeout) the client treats as **not
  visible**.
- On `wake` not visible the daemon plays no sound, drops the audio it buffered since detection
  and sends nothing. The wake sound plays only after `wake` returned visible.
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

## Control side (implemented 2026-12-24, `services/lumenos-control/server/indicator.py`)

- Listener: `/run/lumenos-indicator/wakeword.sock`, bound by lumenos-control inside the tmpfiles
  directory `d /run/lumenos-indicator 2750 lumenos-control lumenos-wakeword` (setgid, so the
  socket is `0660 lumenos-control:lumenos-wakeword` with no group membership). Peer uid must be
  `lumenos-wakeword`; any other peer is closed with no reply. If the user or directory is
  missing, control runs without the adapter and the daemon refuses to listen (exit 3).
- Strict lines: exactly one `\n`, ≤4096 B, UTF-8, no duplicate keys, no NaN/Infinity,
  `schema` the integer 1, exact field set per op. Malformed → `{"ok":false,"error":"invalid"}`.
  All ops share a 40-burst/20-per-s budget (`rate_limited`); toasts 6-burst/1 per 2 s.
- `lease`/`renew`: granted `ttl_s` = requested (5..120). `ok` only when the renderer ACK is
  ≤2 s old, `visible:true` and acknowledges the **current** indicator seq; control waits up to
  1.5 s for that ACK (the seq changes whenever the shown kind changes). Otherwise
  `indicator_not_visible` and the lease is dropped (a failed renew ends it). Expiry is a dead
  man: the glyph goes at `ttl_s` without a renew. `renew` of an expired lease →
  `lease_expired`, unknown → `lease_unknown`. At most 4 leases (`indicator_unavailable`).
  Both kinds held → the feed shows `mic-recording`.
- Screen asleep (decision): control has no display-wake path (lumenos-dim has no input for it;
  the presence file and manual-wake file are root-only), so it reads `/run/lumenos/ui/state.json`
  (owner root or mirror, fresh ≤10 s; anything else counts as awake, like lumenos-dim's
  fail-awake rule). While it says `awake:false`: `mic-recording` lease/renew → 
  `indicator_not_visible`; `mic-listening` is kept (the glyph stays drawn); `voice` states are
  published but answer `visible:false`.
- `toast`: published as a `notify` toast, publisher `wakeword`, ids `wakeword-status` /
  `wakeword-prompt` (replace in place, normal three-toast lane).

### `voice` op

```
{"schema":1,"op":"voice","state":"wake"|"listening"|"thinking"|"answered"|"error"|"idle",
 "request_id":"16 lowercase hex","ttl_s":1..90,
 "level":0..1 (only with state listening, optional),"text":"≤200 printable, one line, optional"}
-> {"ok":true,"visible":true|false}      or {"ok":false,"error":"invalid"|"rate_limited"}
```
- A change of (state, request_id, text) is a new voice seq; control waits ≤1.5 s for a fresh
  `visible:true` ACK of that voice seq (and the current indicator seq) and answers
  `visible:true`, else `visible:false`. The state stays published either way. Play the wake
  sound only after `visible:true`.
- The same (state, request_id, text) again is a keep-alive/level update: no new seq, no wait,
  `visible` reports the current ACK. Levels are coalesced into the feed at most every 100 ms.
- `idle` with the current request_id clears the modal (new seq; waits like a change).
- `ttl_s` is a dead man: without an update the voice state returns to idle at expiry.
- Owner status keeps only the last wake time and the last result (`answered`, `error`, or
  `expired` for a dead-man clear); never the text.
