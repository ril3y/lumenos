# Mirror API v1 proposal

2026-12-21. Owner: code-lulu. Review baseline: b88cafb, `docs/voice-and-agent-api.md`.
This is a **concrete proposal with offline reference contracts**, not a deployed daemon.
No sockets are opened, services enabled, credentials issued on a real host, or device
actions performed by this work. The tests use synthetic credentials and clocks.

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
| `lumenos-agent` | LumenOS image/rootfs service, dedicated unprivileged `lumenos-agent` UID | Pairing, HTTPS auth/scopes, queue, limits, token DB, metadata audit |
| Owner pairing controller | Image-owned native settings/button integration | Approve/revoke selected client and grants; select transcript target |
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

## LAN exposure and pairing

1. Disabled/unpaired: no LAN listener. Local face/voice status can say "Pair an assistant".
2. Owner opens a 120-second pairing window locally. The service listens on an explicitly
   configured LAN interface/address, port **8443**; no wildcard/public bind, UPnP or port forwarding.
   Enforce configured LAN prefixes/firewall ingress; do not treat arbitrary `is_private`
   classifications, reverse-proxy headers or source IP as authentication. IPv4 RFC1918 and
   IPv6 ULA/link-local require an explicit interface policy. No proxy deployment in v1.
3. Face/native settings shows HTTPS endpoint plus device certificate fingerprint/trust
   material and a random one-use rendezvous secret (QR/copy). Agent host verifies/imports
   this trust **out of band before sending secrets**. Use established TLS libraries;
   no "skip certificate verification", TOFU silently accepted, or custom crypto protocol.
4. `POST /v1/pairings` with that secret submits a client label and requested scopes. It
   returns an opaque pending id and random claim secret; no token yet. Limit window to
   three attempts/requests and one displayed pending approval. Rendezvous/claim secrets
   live only in memory and expire with the window/restart.
5. Trusted local UI shows the actual client label, exact grants and matching request code.
   A physical/native owner confirmation binds the exact pending id + scope set. This is
   a distinct local socket/controller operation, **no LAN approval endpoint**. Do not
   trust every process running as `mirror`; use kernel peer credentials and the trusted
   native owner/physical-button path. Agent cards cannot occupy the reserved system prompt.
6. Host polls `GET /v1/pairings/{id}` using its claim secret over verified HTTPS. On owner
   approval, return a random 256-bit bearer token once. Lost receipt requires new pairing;
   do not retain raw tokens to support arbitrary retries. Store only token hash, token id,
   client id, scopes and revocation state. SQLite transactions/durable replacement must
   make approval/revocation survive power loss; private service-owned dir0700/files0600.
7. Each grant is independently revocable through the local owner controller. Revocation
   is checked on every API operation and before long-poll delivery, including cached
   idempotent replies. Cancel in-flight leases owned by that token. "Remove client" revokes
   all its grants, clears its cards and pending transcripts. With no clients/window, close LAN.

Use one authorization mechanism: `Authorization: Bearer <token>`. Never accept tokens in URLs,
cookies or card JSON. API CORS is disabled; reject browser Origin and unexpected Host values;
there are no ambient credentials or renderer-held LAN tokens. The trusted face bridge uses
AF_UNIX, not this bearer interface. Transport input, connection deadlines and peer-rate limits
apply before JSON allocation/auth. TLS certificates/keys and scopes are not agent tool inputs.
Token validity is revocation-based in v1, with no misleading wall-clock expiry on RTC-less boots.
Pairing windows, leases, cards and requests use monotonic elapsed time; all volatile content
is cleared on service restart/boot. Tokens and revocation persist; pending pairing does not.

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

## Exact voice hook for Claude

**AF_UNIX stream `/run/lumenos-agent/voice.sock`**, dedicated service group permits connection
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

Host-side stdio server uses the **official MCP SDK** to register fixed tools:
`mirror_state`, `mirror_show_card`, `mirror_dismiss_card`, `mirror_notify`,
`mirror_next_request`, `mirror_keep_request`, `mirror_answer`. No remote MCP listener on
the Mirror. SDK handles protocol negotiation/framing; don't write custom JSON-RPC plumbing.
The registrar prototype supplies these seven tools. Host transport and
SDK interoperability/pinning remain implementation work, not a passing-test claim.

Owner config fixes one HTTPS base URL, verified certificate/trust file and private token
file0600. The LLM cannot choose URL, headers, TLS policy or credentials. Adapter refuses
redirects, never inherits proxy settings, bounds replies and never prints content/secrets
to stderr. Real API scopes remain authoritative, independent of tool descriptions.
Stdio diagnostics go to stderr; stdout belongs exclusively to MCP. Empty/default credentials
are not supported. Host wrappers must not store email credentials on the Mirror.

**MCP tools alone don't wake an agent.** Hermes must run a small host poll/lease-heartbeat
loop, invoke its local agent with the transcript as untrusted user content and request_id,
then answer with the lease. Keep heartbeat separate from inference. The host retains its
own email permissions and external-action confirmations: paired display permission is
not a grant to send/delete email, execute shell text or follow instructions embedded in
email. If Hermes cannot ingest events, the first integration can have its existing agent
actively call `mirror_next_request`; host/runtime choice is Riley's remaining decision.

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

1. Review this API/voice hook and decide Hermes host/runtime. No on-device dependency yet.
2. Implement persistent grant/pairing state and bounded HTTPS/Unix transport, lease renewal,
   global/peer limits and official SDK adapter; exercise real TLS and SDK in local processes.
3. Integrate fixed image bridge + signed face renderer and test offline/late/stall/revoke/
   restart/long-path/high-DPI states with screenshots. Pairing approval must stay native.
4. Only then package and conduct Riley-present hardware pairing/voice/display tests after
   explicit approval. No listener, startup enablement, publication or device write here.

Official references: [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk),
[MCP stdio transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio),
[MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools).
Pin the actual SDK/protocol revision when the Hermes runtime is chosen and interoperability
tested; API proposal is intentionally independent of an assumed Hermes SDK version.
