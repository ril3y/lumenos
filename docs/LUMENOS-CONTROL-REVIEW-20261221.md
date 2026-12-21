# lumenos-control build review packet

Local review candidate only; no device/host install, account/password change,
root execution, real key issuance or Hermes registration. All test credentials
are synthetic. Base: `cce2085` on `feat/mirror-agent-api-code-lulu` (which includes
`d811535`). Test-first runtime commit: `b6e4ea8`.

## Implemented

- Runnable aiohttp HTTPS owner site and Display API. The web process refuses root.
- Dedicated root socket-activated PAM helper in C: fixed `mirror` account,
  kernel peer credentials for only the control user, bounded input and runtime,
  authenticate + account checks, locked/empty/expired password refusal. No login
  session, password change, generic command or privileged writer endpoint.
- Owner cookie/CSRF/Origin/Host separation, reauthentication for key changes,
  logout/account-change/idle/max-age invalidation, including a slow-PAM/logout race.
- Persistent per-key name/scopes/expiry/created/last-used, one-time key text/QR,
  hash-only token storage and revocation. No default credentials.
- Typed POST show/notify/clear, DELETE own show/id, GET state. Request IDs are
  payload-bound; replay doesn't renew TTL. Per-key namespaces, quotas, rates,
  monotonic TTL and revision-bound owner dismissal. State says kiosk_unavailable
  when the local face hasn't polled recently; no camera/audio state is exposed.
- FULL-sync SQLite settings/grants and bounded redacted audit. Clock rollback
  refuses rather than extending expired grants. Audit failure rolls back volatile
  publication. Peer subnet checks and exact Host reject rebinding/proxy headers.
- Separate kernel-UID-checked Unix kiosk feed and dismissal; fixed lumenos-web
  proxy routes. Its new GET path requires its exact loopback Host as well.
- Default MCP tools now show/notify/clear/get_state using the typed API. The old
  --requests profile is explicitly the legacy offline prototype, not implemented
  by this runtime. No playback tools falsely advertised.
- Offline NEW-overlay staging/receipt, ARM64 helper check, systemd/PAM policies,
  and explicit NEW per-unit TLS provisioning with fingerprint output.

## Companion UI

Repo `/fast-pool/projects/lumenos-ui-code-lulu-display`, branch
`feat/typed-display-code-lulu`, tip `0986142` (base `19b4933`).
Tests-first commits `f81dbe2`, `2837b10`, `92516d1`; implementation `18bafc5`,
`f49ada1`; platform compatibility `0986142`.

Eight typed content shapes, schema + executable validator, plain component DOM,
local QR generation, no agent HTML/JS/CSS/navigation/remote image URLs. The real
kiosk polls the fixed bridge, applies owner units, expires messages and posts
observed-revision dismissal with no LAN credential. Stage at x60/y200–x1020/y1860,
black background, glance/read hints and 150/120/64/48/36/28 tokens on the physical
canvas. Context clock/weather stays above it. Idle widget redesign is not part of
this change. Existing API-1 images must refuse the new UI: platform_api is now 2.
Do not advertise API 2 in an image until this component, permissions and proxy
are packaged and validated together. No UI release was published here.

Schema copy in the image service and the UI export are byte-equal. Eight
`tests/fixtures/control-display-cases.json` values were normalized through the
Python validator and Node's actual UI validator and compared equal.

## Evidence / tests

`services/lumenos-control/evidence/` contains results and owner screenshots
1120×860/DPR1 and 540×960/DPR2 (one-time secret hidden before capture).

- Runtime/core + real local TLS/Unix: 14 tests.
- Offline staging + helper warnings-as-errors compile/non-root refusal: 3 tests.
- Existing kiosk + new fixed proxy/rebinding check: 19 tests.
- Agent model/MCP registration: 32; owner model: 17; HTTPS client: 8;
  real SDK stdio/TLS for all four typed tools: 2; reference DOM: 3.
- Owner browser walkthrough: sign in, create key/QR/hide, save, revoke, sign out
  at both viewports. Real PAM is injected, never called during browser tests.
- UI: 43 Node tests, 6 reproducible release tests, 24 browser type/viewports,
  plus full kiosk show/close/revision-bound dismiss with approved Stage tokens.
  UI screenshots/logs in its `evidence/display-v1/`.

Commands and image assembly details: `services/lumenos-control/server/README.md`.
SDK tests use the isolated `lumenos-control-mcp-test-env`; no Hermes environment
or config was modified. TLS client verification remains mandatory. Only the
synthetic browser fixture ignores its own temporary cert; the real TLS/MCP client
refuses a wrong cert before Authorization.

## Review / integration limits

Actual PAM on the target, its account policy, ARM64 helper runtime/packaging qualification,
certificate provisioning/fingerprint delivery through lemonshatter, LAN binding,
startup permissions and device rendering need review/qualification with Riley.
The original stage script creates only an overlay. The subsequent offline image
integration is described below; target qualification is still pending.

Image/gallery are typed but asset admission is not yet implemented: capability
is false and the renderer visibly refuses. Native video/audio/volume/pause are
also unavailable; no playback or speaker safety claim is made. Persistent units
are applied to the UI; idleSleepSec is labeled requested/pending because physical
backlight integration is not implemented. Updates/app installation are visibly
unavailable rather than unsafe generic root endpoints. No production credential
can be handed to the voice bridge until owner provisioning and device approval.

## Reading-size follow-up

Tests-first control commit `0a19146` and UI commit `b077f74` cover owner textScale
and prioritized columns. Owner presets 0.85/1/1.25/1.5 persist and reach the renderer;
invalid values, including booleans, refuse. Table columns accept label + priority
0–5 (lower first), legacy strings normalize to priority 2. Nine producer fixtures
now replay against the actual UI validator (`LS_DISPLAY_UI` harness).

The UI follow-up includes 45 Node tests, 6 release tests, and the 96-state scale
matrix (eight maximum-content types × four presets × three viewport/DPR pairs),
checking 3,199 pages. Real local PNG fixtures must decode; image-error placeholders
stay hidden. Exact six token values and Stage margins, clamped lines, paging,
visible controls and absence of overlap/scroll are asserted. The shared tokens
are ready for legacy idle consumers, but this is not the separate idle-widget
conversion; its reserved reflection gap is unchanged here.

Runtime/TLS/Unix tests now total 15, plus 2 cross-validator/schema tests; owner
browser walkthrough also selects and persists Extra large. Evidence files have
been refreshed. No device actions.

## Ambient placement correction

Default content no longer takes over. Placement enum toast/card/half/stage is
shared by both validators and exposed as a named MCP argument. notify defaults
to toast, media/video to stage, and other types to card. Normalized acknowledgments
include placement. The UI now has a placement manager + keyed per-card renderer,
measures content-sized windows, stacks them, and dismisses the oldest for space.
An arriving snapshot is bound before overflow callbacks, preventing lost eviction
reports. The settings scale is applied atomically with the snapshot. Single-page
ambient cards omit the pager; Stage still requires an explicit request except
video. Ambient clock/weather remain visible. Root dismissal events are audited.

`host/demo-display.py --config PRIVATE_CONFIG --mode both --pause 3` makes real
curl + actual stdio MCP show/notify/clear/state calls; sample headlines are clearly
labeled. --include-stage explicitly opts into a takeover then clears it. Credentials
stay in private files/stdin, not argv/env/temp files. The actual demo was replayed
against a local synthetic TLS runtime; a wrong certificate refused before key use.
Nothing ran against the Mirror. Instructions: host/DEV-CALLS.md.

UI tests now 49 Node +6 release; card and Stage maximum-content matrices each
96 states (4528 +3143 pages), plus four-factor stacking/toast/half/Stage/eviction
walkthrough and full-kiosk show/dismiss. The old forced-Stage previews remain
historical evidence, not the default product behavior. Idle conversion and native
media/asset qualification remain the previously stated limits.

## Transport-neutral core and offline image integration

Test-first commits 50738fb and e425a4b now pass. Live policy moved from runtime.py
into contract.DisplayCore: validation, limits, persistent grants, placement, TTL,
rate, idempotency and audit/refusals. Adapters map credentials to a grant id;
scopes/expiry/revocation are rechecked in the core, before cached replies.
Owner and kiosk capabilities are opaque principals, not caller-supplied uid fields.
Nine core tests cover fake HTTPS/voice/approved-bond mappings, shared rate, revoked
retries, foreign ownership, forged principals, validation and direct refusal audit.
No BLE/voice transport is implemented or claimed. The original Contract alias is
an explicitly named LegacyContract compatibility model, never the live server.

Offline image preparation installs a hash/mode receipt, units, PAM policy, sysusers
and the reviewed helper. Fresh and container builds forward --control-dist; the
container mounts it read-only. Debian dependencies are explicit. The API-2 release
capability is accepted only with a validated control component, and an API-2 UI
refuses installation before any mutation otherwise. The HTTPS unit remains gated
by root-provisioned per-unit control.json. No credentials, TLS key or database are
included in the overlay. No account/service/device changes ran on the host.

ARM64 helper built twice identically: SHA-256
9c689db256c38aebabd5c2adb50f8e3b6076d3d937d5773555b5f529ffb35728.
Compiler GCC 14.2; frozen PAM ABI headers and library from the local r2-preserve
image readback (not snowcrash or the protected backup store). Build receipts are
in services/lumenos-control/evidence/arm64-helper-*.json. The target ELF was never
executed. Overlay validation checks the installed flat core/runtime import too.

Local checks: 62 control tests (3 optional environment skips), plus 94 image,
profile, package, updater, UI-install and container orchestration tests pass.
The actual curl and official-SDK MCP synthetic HTTPS replay is included; expected
wrong-certificate handshakes are refused. No real PAM authentication was tested.
Renderer remains UI commit 67ad9eb, with its previously recorded matrices.

Coordinate with Claude before integration: his separate c6f816a daemon is an
alternative implementation, not a second service to layer into this image.
Use one reviewed server. Certificate fingerprint UX, first-boot provisioning,
network binding and ARM64 PAM must be qualified before calling this deploy-ready.

Offline artifact: /fast-pool/projects/lumenos-control-offline-20261221/lumenos-control-overlay.tar
(225280 bytes), SHA-256 3f5c8aaf64b274fe019998c8199f428c3991b0df384c3150d52feda63d75d8bd.
ARTIFACT.json and component.json sit beside it. The tar records root ownership;
the local staging tree remains owned by the build user. This is immutable payload
for review, not an installer or a complete image. Fresh-build integration is wired;
the runtime-only derive-from-parent path does not add new Debian packages or service
accounts and is not qualified for this addition. It fails the API-2 component gate
rather than silently advertising an absent service. Do not bypass that gate.
