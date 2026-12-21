# Mirror API v1 under lumenos-control

2026-12-21. Owner: code-lulu. Review baseline: b88cafb, `docs/voice-and-agent-api.md`.
The owner website and service naming are now specified in [lumenos-control](lumenos-control-v1.md),
which supersedes the original pairing/bootstrap sections. This is a **concrete proposal
with offline reference contracts**, not a deployed daemon.
No production listener is enabled, real credentials issued, or device actions performed
by this work. Tests use synthetic credentials/clocks and an ephemeral loopback HTTPS
fixture for the standalone MCP adapter. See [zeus integration](hermes-zeus-integration.md).

## Changes to the draft

* LAN-only is necessary, but LAN traffic still needs confidentiality and peer authentication.
  Use **HTTPS**, owner-verified device trust, and scoped bearer tokens. No plaintext mode.
* Start with **agent-initiated long-poll**, not webhooks. No agent-selected destination URL
  on the Mirror, no outbound transcript forwarding, no webhook SSRF/retry ambiguity.
* v1 cards contain **plain text only**. No Markdown, HTML, JavaScript, links, remote images,
  SVG, embeds, command buttons, email actions or arbitrary resource fetches. Remote images
  need a separate reviewed upload/decode contract later; URLs plus a size limit are insufficient.
* Pairing is an owner action through an image-owned trusted local controller. A paired
  agent, ordinary card, or JSON `approved:true` can never approve another client.
* Transcripts go to **one owner-selected agent**, not every client that can read requests.
  State presence is separately scoped; camera/audio are never part of this API.
* Audit records identify actions and principals, not email text, transcripts or bearer tokens.

## Ownership and packaging

| Piece | Location | Authority |
|---|---|---|
| `lumenos-control` | LumenOS image/rootfs service, dedicated unprivileged `lumenos-control` UID | Pairing, HTTPS auth/scopes, queue, limits, token DB, metadata audit |
| Owner controller | Image-owned website + narrow PAM/writer helper | Authenticated owner creates/revokes grants and selects transcript target |
| Voice producer | Claude's image service, **dedicated `lumenos-voice` UID** | Submit bounded text only via `voice.sock` |
| Face bridge | Image-owned `lumenos-web` loopback endpoint | Read card feed; local dismiss; never a token-management proxy |
| Assistant card view | Signed `lumenos-ui` release | Render bounded literal data and lifecycle state, no auth authority |
| Hermes MCP adapter | Owner's Hermes machine | Fixed Mirror tools over stdio MCP; one private HTTPS client configuration |

Auth/approval must not move into the independently updatable UI. Do not extend the kiosk's
existing loopback HTTP listener onto the LAN. The API service has no root/device operations,
camera/microphone/DRM groups, shell execution, arbitrary filesystem reads or email credentials.
It must not gate boot. Proposed systemd hardening: `Type=exec`, dedicated user,
`NoNewPrivileges=yes`, `ProtectSystem=strict`, `ProtectHome=yes`, `PrivateDevices=yes`,
empty capability bounding set, private runtime/state dirs and only required AF_UNIX/INET/INET6.
Actual unit, TLS listener, owner controller and persistence implementation require review;
none is added to the image by this proposal.

## LAN exposure and owner-created keys (updated scope)

The single `lumenos-control` HTTPS listener serves an image-owned owner website and the
agent endpoints below. It can serve the password login page before any agents exist;
**agent endpoints remain unusable without an explicit grant**. The previous proposal's
agent-initiated pairing window is superseded by Riley's owner-created API keys.

Owner logs in using the existing Mirror password via a dedicated PAM helper. "Add agent"
asks for name and exact scopes, requires an intent-bound password recheck, and shows the
new key once with HTTPS endpoint/trust material and MCP configuration. Only the token hash
is stored. Agents cannot create grants or enter the owner-cookie realm. Physical/native
actions can disable remote control or support recovery; agent cards cannot approve grants.
No raw tokens go into logs, localStorage, URLs or cookies. Transport and lifecycle details,
including the real browser self-signed TLS onboarding limits, are in the control proposal.

Bearer auth remains `Authorization: Bearer <token>`. Do not accept cookie sessions on these
agent routes, nor agent tokens on owner routes; reject mixed credentials. Browser access to
agent routes is not CORS-enabled. Local face/voice use distinct authenticated Unix channels,
not the LAN owner's cookie. Per-client optional expiry requires a valid trusted clock after
boot; non-expiring revocable keys work without a misleading RTC-dependent expiry promise.

## Public HTTPS endpoints

No camera, audio, file, shell, browser-navigation, system-setting or arbitrary URL operation exists.

| Endpoint | Scope | Result |
|---|---|---|
| `GET /v1/state` | `state:read` | `{schema:1,display:{awake,page}}`; only `presence:read` additionally permits a boolean presence field |
| `POST /v1/cards` | `cards:write` | Create an owned card; returns schema/id/TTL |
| `DELETE /v1/cards/{id}` | `cards:write` | Delete own card; absent id is idempotent; another client's id returns404 |
| `POST /v1/notify` | `notify:write` | Plain-text toast, fixed10s TTL, same quotas; never wakes display or impersonates system UI |
| `GET /v1/requests?wait=0..25` | `requests:read` | One leased transcript routed to this client, or204 after bounded wait |
| `POST /v1/requests/{id}/lease` | `requests:read` | Renew own live lease by30s, capped by request's original300s lifetime |
| `POST /v1/requests/{id}/answer` | `requests:answer` + `cards:write` | Answer the exact lease with a card, atomically marking request answered |

Card/notify/answer POST mutations require `Idempotency-Key` (1..64 ASCII identifier; recommend UUID).
Cache `(client,key,operation,payload digest,response)` for600s: identical retry returns the
same result; changed payload/operation gets409. Revoked token never gets a cached result.
Card create and request answer are one transactional mutation in the real service; do not
mark a request answered before its card exists. Lease renewal needs a live token-bound lease;
expired/reassigned leases cannot be renewed or answered. Never broadcast or automatically
reassign a failed agent's transcripts to a different agent.

Card body (exact keys, UTF-8 byte limits):

```json
{"title":"Important emails","body":"Two messages need your attention.",
 "items":["Alex: review by Friday","Sam: meeting moved"],
 "ttl_seconds":60,"priority":"normal"}
```

Title:1..120 bytes, single line; body:0..4096 bytes, newline/tab allowed; up to10 items,
each at most240 bytes. TTL integer5..300 (booleans rejected); priority `normal|attention`.
No arbitrary keys, markup fields, image URLs, actions or nested card objects. Agent-written
markup-looking strings are literal text. Attention is ordering only, not authority to wake
the screen, cover native approval prompts or prevent local dismissal. Card source labels
come from the approved client record. Replies use `{lease_id,card:<the same card object>}`.

Lease response:

```json
{"schema":1,"request_id":"service-generated-uuid","text":"Show important emails",
 "lease_id":"opaque-token","lease_seconds":30,"expires_in":300}
```

No wall-clock timestamp is needed for delivery; optional client timestamps are metadata,
never ordering/expiry authority. `schema:1` successful bodies. Errors are `{schema:1,error:{code}}
with stable codes and HTTP400 malformed,401 auth,403 scope,404 not-owned/absent,409 conflict,
429 limit (Retry-After),503 no selected agent. No stack traces, request echo or secret logs.

## Limits, privacy and audit

* JSON request16KiB **streaming byte cap**, duplicate keys and non-finite numbers rejected,
  nesting at most12. Chunked bodies/oversized Content-Length rejected before buffering.
* Cards:8 per client /16 total, max3 visible; rest are bounded pending cards, locally
  dismissible. Toasts share the card count. No silent priority escalation or indefinite TTL.
* Requests:32 total, text4096 bytes, lifetime300s, lease30s renewable within that lifetime.
  Clear transcript text immediately after answer/cancel/expiry. At-least-once delivery;
  external agent effects are **not** exactly-once. Host must deduplicate using request_id.
* Authenticated client bucket30 calls/minute, burst10; global120/minute, burst40; one
  outstanding long-poll/client, max16 connections/8 waiting polls, request/read/write
  deadlines. Unauthenticated per-peer bucket6/minute plus a global cap; use socket peer,
  never X-Forwarded-For. Voice ingress independently12/minute, burst2, with backpressure.
* Metadata audit: client/token id, action, object/request id, outcome, byte count and time
  quality. No tokens, email bodies/subjects, transcripts, images, URLs, lease secrets or
  prompt text. Bound storage10MiB/7days; rotate/drop oldest, don't fill rootfs. Core actions
  must continue if optional audit persistence fails, with a visible local audit-health flag.
* Owner controller shows paired clients/grants, selected assistant, queue health and revoke
  controls. Agents cannot query the audit or administer pairing. Sensitive display content
  is volatile; no durable transcript/card history. Display asleep stays asleep on pushes.

The reference contract currently models per-client limits and bounded memory. A network
daemon must additionally implement global/peer/connection limits, persistent revocation,
socket credential acquisition, TLS and all transport limits before deployment.

## Optional local-STT voice hook (zeus v1 supersedes free-form STT here)

For the optional local-transcript path only (the current zeus bridge uses bounded audio
upload instead; see [integration](hermes-zeus-integration.md)):

**AF_UNIX stream `/run/lumenos-control/voice.sock`**, dedicated service group permits connection
but **SO_PEERCRED must equal the configured `lumenos-voice` UID**. No hard-coded numeric UID;
resolve image-created accounts. A shared `mirror` UID cannot distinguish voice from kiosk.
The socket is not the owner-controller socket. One newline-delimited JSON object/connection,
maximum8KiB including newline,3s read/write deadline. One bounded reply, then close.

```json
{"schema":1,"request_id":"voice-generated-uuid","text":"Show important emails","ts":null}
```

Use a stable generated id for retries of the same utterance; `ts` may be an ISO8601 string
only after synchronization, otherwise null. It is informational only. No audio paths,
sample arrays, URLs, arbitrary agent name, credentials or command fields. The agent service
uses its owner-selected target and assigns the authoritative public request_id:

```json
{"schema":1,"request_id":"service-generated-uuid","status":"pending"}
```

Identical voice id+payload retry returns that request; same id/different text gets409.
No target returns503 `no_selected_agent`; full queue/rate returns429. These are visible
voice/face states, not successful handoffs. Voice should retry transient socket failures
with the **same** id, never spool audio or unbounded transcripts. Runtime dir clears on boot;
dedup is intentionally per daemon lifetime. Local built-in intents remain Claude's path;
do not send handled built-ins to an agent. Agent completion/cancel status can be read from
a separate read-only voice-status operation later; v1 needs only enqueue acknowledgement.

## Face rendering and interaction

Image-owned bridge exposes `/api/assistant/cards` only on existing loopback web service,
fed over a separate restricted Unix socket; no raw token/lease/transcript queue is exposed
to the kiosk. Bound feed128KiB, validate schema, return top cards with remaining TTL and
service health. Local dismiss uses exact existing Origin/custom-header checks and a fixed
Unix operation; never forwards arbitrary LAN endpoints or pairing approval. State read
comes from existing scalar feeds with an allowlist, no camera/sensor file passthrough.

Signed UI adds a reserved assistant panel: stable source label, title, short body/list,
Dismiss and native "Close assistant"; separate system status shows Listening/Transcribing/
Waiting for Hermes/No paired assistant/Offline/Expired. Agent strings cannot alter those
statuses. Existing scene remains visible; limit height, wrap long text, provide keyboard
focus and accessible contrast. Do not rebuild whole app every progress tick: keyed card
nodes preserve focus/clicks; change only affected nodes. Face polling uses the fixed local
endpoint; count down TTL with performance.now and clear stale cards on feed failure/expiry.
The supplied `face/assistant-cards.mjs` is a **literal-rendering reference**, not integrated
UI: keyed updates, local expiry scheduler, layout/screenshots and bridge remain to implement.

## MCP and the actual Hermes handoff

Riley confirmed Hermes0.23.3 on **zeus**, with Qwen loopback at127.0.0.1:18090 and MCP.
The [zeus integration](hermes-zeus-integration.md) now specifies the runnable stdio wrapper,
verified CLI registration template, private certificate/key configuration and voice split.
Default tools are `show_card`, `notify`, `clear`, `get_state`; optional local transcript queue
mode adds `next_request`, `keep_request`, `answer` only at trusted server startup.

The official mcp2.3.0 SDK handles framing/negotiation; it and transitive dependencies are
hash-pinned in a separate host environment. Actual SDK stdio+synthetic TLS tests pass;
Hermes registration and live Mirror interoperability have not been performed. The Mirror
HTTPS/owner service remains a proposal, not a deployed endpoint. Credentials remain outside
model arguments; the host adapter refuses plaintext, redirects, public peers and oversized
responses. It does not inherit proxy settings or disable certificate verification.

Claude's bridge now sends bounded audio to **paired zeus** for STT and invokes Hermes itself;
no text-to-speech. Update owner privacy copy: the earlier "only transcript leaves Mirror"
assumption no longer describes this mode. Host/bridge audio HTTPS trust, per-turn ownership,
and atomic fallback-only publishing must be agreed before integration to avoid two cards
from both MCP and the bridge. MCP tools don't themselves wake the agent; Claude owns that
host event loop and explicit hands-free allowlist. No --yolo, email send/delete grant or
root authority comes from pairing this display. Email tool availability is still unproven.

## Test-first evidence and implementation checkpoints

Tests committed before implementations; initial missing-module failures observed.
Executable reference covers hashed grants, owner/voice peer separation, revocation, scopes,
plain card schema, idempotency, expiry, ownership, lease redelivery, targeted transcripts,
queue/rate bounds, audit redaction; DOM tests reject innerHTML/resource setters; MCP adapter
tests fix tool set and routes. No network listeners, camera/audio, model or email calls.

Run:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_agent_*.py'
node --test tests/test_agent_face.cjs
```

1. Review this API plus owner proposal and the confirmed zeus voice split. No on-device dependency yet.
2. Implement persistent owner grants and bounded Mirror HTTPS/Unix transport, global/peer
   limits and actual Hermes integration. Standalone SDK/TLS adapter fixture tests already pass.
3. Integrate fixed image bridge + signed face renderer and test offline/late/stall/revoke/
   restart/long-path/high-DPI states with screenshots. Pairing approval must stay native.
4. Only then package and conduct Riley-present hardware pairing/voice/display tests after
   explicit approval. No listener, startup enablement, publication or device write here.

Official references: [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk),
[MCP stdio transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio),
[MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools).
Pin the actual SDK/protocol revision when the Hermes runtime is chosen and interoperability
tested; API proposal is intentionally independent of an assumed Hermes SDK version.
