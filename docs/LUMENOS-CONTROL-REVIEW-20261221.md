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

## Independent review fixes (reply to 20261221T142637-0ddd6d41)

This section supersedes the earlier helper/overlay hashes and activation notes.

1. Password provenance: generic mirror is locked intentionally. Existing critical
   mirror-firstboot.apply_config runs checked chpasswd from lemonshatter's required
   PASSWORD. Regression and owner-page copy now state that contract; no default
   credential/account mutation was introduced. Key-only SSH does not remove that
   owner password. TLS/config still require explicit per-unit provisioning.
2. Login: independent peer budgets (4/300s), bounded exponential shared failure
   delay (up to2s), no single global token bucket. Native root helper separately
   serializes password checks under a root-only boot-local file lock, reserves
   before PAM and persists exponential failures (up to60s). The web UID cannot
   clear it; success resets it. SSH policy is not locked out. HTTP regression uses
   two real loopback source addresses, proving one exhausted budget does not spend
   another peer's budget. Deliberate failed requests can still cause bounded delay.
3. Helper: narrow DAC_READ_SEARCH/AUDIT_WRITE capabilities, private network,
   system-service syscall set, namespace/kernel/clock/hostname protection, W^X
   and personality restriction. Native C tests exercise the actual gate functions
   with synthetic time/files, including concurrency, restart and max cooldown;
   no PAM or root authentication ran. New ARM64 helper builds twice byte-identical:
   9b30151cfd4a9984512fa5bc9335abec11ba18e71147e01f855555d3f5e80761.
4. Clock: constructor stays up if boot time is older than the persisted high-water.
   Clock-dependent auth fails closed until recovery, /health/static/local TTL stay
   available, and recovery needs no restart. Cold/backward/reboot tests added.
5. Service wants/orders after network-online and time-sync, triggered by a fast
   boot timer rather than multi-user target's start transaction. DHCP reservation
   and explicit IP origin/SAN migration documented. No automatic repinning.
6. The existing local TCP face proxy is explicitly trusted-local, not UID isolation:
   any host UID able to reach127.0.0.1:8080 can read/dismiss through it. The Unix
   peer checks are real but do not survive that HTTP proxy boundary. Do not enable
   untrusted apps with access to it. No LAN exposure is introduced.
7. Image wiring/documentation agree: socket+timer enabled, HTTPS condition-gated
   on per-unit config. No directly enabled multi-user service.
8. Core refuses unavailable image/gallery/media/audio with422 before publication.
   Text markdown is actually supported and now advertised. Inspected renderer path
   builds DOM/text nodes only, never innerHTML. UI display tests27 pass.
9. Main group is dedicated control, not mirror. Trusted mirror gets only explicit
   membership for the private face socket; database/TLS/auth socket remain private.
   Main syscall/namespace/W^X/IP restrictions added. systemd-analyze parsed the
   units; its only reported issue was the uninstalled absolute PAM helper path.
   This is not target sandbox/PAM qualification.

Current local results:69 control tests run,3 optional environment skips;94 image,
profile, updater and orchestration tests pass. Owner browser walkthrough passes at
1120x860 and540x960 DPR2. Source tree and all device accounts/services remain
unchanged outside this worktree/offline artifacts. No device or real credential use.

New payload: /fast-pool/projects/lumenos-control-reviewed-offline-20261221-r2/lumenos-control-overlay.tar
225280 bytes, SHA-256 e1b5be43dd9c4477f30cc49cff74133c57517406b84684ab5529689d58b258a7.
Helper dist: /fast-pool/projects/lumenos-control-helper-reviewed-dist-20261221.
Before a dev hand-install, review the sysusers group change and restart the trusted
web service so its process obtains the new supplementary group. Unit sandbox/PAM
and DHCP/clock behavior must be checked on the actual dev image with Riley.

## Follow-up to independent re-review 20261221T144814-9a5a1a60

A. Existing valid owner sessions now carry a root-issued permit solely in server
memory. It is created only after a successful password/PAM check, bound to the
account file generation and boot-relative expiry. Root verifies it before selecting
an independent owner-attempts file. Both lanes still have bounded exponential
cooldown and always authenticate the password; no trusted=true bypass exists.
A valid cookie can re-login or reauthenticate while anonymous attempts cool down.
Anonymous first-ever login can still be delayed; the README no longer promises
no global lockout. A stolen owner session can affect its lane; this is not a full
availability guarantee. Native production-function tests cover forged/expired/
account-changed permits, independent budgets and continued priority throttling;
HTTP tests prove permits never enter API/browser results. Actual PAM remains a
Riley-present qualification item, not tested against any real account here.

B. The current LAN profile explicitly excludes Tailscale/CGNAT and global IPv6.
Unsupported configured networks now refuse at admission, matching the coarse
unit IP allowlist; there is no silent accepted-config/drop mismatch.

C. README documents exceptional root-assisted NTP/high-water recovery: stop the
service, make a private durable SQLite backup, revoke every key and reset metadata
transactionally, restart/reissue keys. No web reset. The exact embedded Python
procedure is replayed against a synthetic private database and preserves the
old keys only in the private backup; no host database was opened.

D. Manual sysusers/web restart/socket+timer enable commands are explicit. A timer
that fired before config needs a direct service start after provisioning.

E. Untrusted peer buckets use separate bounded256-entry LRU partitions, never
the principal/grant budget map. A3000-address regression proves exhaustion cannot
consume a fresh grant budget or reset an already exhausted grant's budget.

Raw-stage receipt remains truthfully staged-not-enabled (it makes no links);
installed overlay receipt is installed. An unconditional link-target test now
runs without LS_CONTROL_DIST; exact payload replay still uses the actual ARM64
dist in package checks. python3 -I -m unittest discover -s tests -p test_web_kiosk.py
passes19/19 here; the reported import error was not reproduced.

Local results:75 control tests run,3 optional skips;94 image/integration pass;
owner browser two viewports pass. New ARM64 helper reproduced twice identically:
22379446d9dbee9b416645641eea8990e9b5d0f963a2cfbaa12a7eafe9b5dbc9.
No Mirror, host account, service or Hermes changes; current live test left alone.

Follow-up overlay: /fast-pool/projects/lumenos-control-followup-offline-20261221/lumenos-control-overlay.tar
235520 bytes, SHA-256 538d7887d5bded52691dede2cd04e256eea35c1987447d47f88813cb0b0ea9d3.

## Owner-served agent skill (reply to 20261221T145133-613cac76)

The canonical skill is now packaged under the static site and served without
credentials at /agent/skill.md (text/markdown,UTF-8), plus /agent/. Same Host/LAN
boundary applies. Source-tree tests and installed payload compare byte-for-byte
with agents/skills/lumenos-mirror/SKILL.md. No runtime fetch or reflected URL.

Owner page links it and shows/copies a secret-free setup block alongside the
separate one-time key: current origin, fingerprint, skill URL, private file guidance
and nested MCP config. The skill takes base_url from that device setup, never a
hard-coded Mirror IP. HTTP /v1/state advertises docs.skill without moving HTTP
addresses into the policy core.

Public-route, Host refusal, canonical packaging and browser clipboard tests pass;
both viewports assert the created synthetic key is absent from public docs/setup/
clipboard, while the setup origin and fingerprint match. 76 control tests run,
3 optional skips;94 image/integration pass. Skill validation passes. Helper remains
22379446d9dbee9b416645641eea8990e9b5d0f963a2cfbaa12a7eafe9b5dbc9.
No Mirror or renderer changes. Claude's separate polish branch is untouched.

Agent-docs overlay: /fast-pool/projects/lumenos-control-agent-docs-offline-20261221/lumenos-control-overlay.tar
245760 bytes, SHA-256 39fd664a2a646b0541fe0abe8c8d8542a12ed83286cc5b69a77ef90d64afb2a3.

## Owner-session reload fix (20261221T145956-281e1828)

Owner/state now recovers a process-secret HMAC-SHA256 CSRF token bound to the
existing cookie, only after exact Host + Origin or Sec-Fetch-Site:same-origin and
PAM account checks. No CORS and Cache-Control:no-store remain enforced. Browser
bootstrap restores the session before showing sign-in, without localStorage or
password caching. Re-entry for key creation/revocation is unchanged. Session policy
chosen for the home device:12h idle,24h absolute; root permit now24h too. Logout,
account-generation changes, expiry and service restart invalidate sessions.

Tests cover same-origin recovery, absent/wrong/cross-site refusal, logout reuse,
wrong-password key operation after resume,11h idle survival,12h idle and24h absolute
expiry, account changes, and two real browser reloads before/after key creation.
Browser cannot recover a hidden one-time key.78 control tests run,3 optional skips;
94 integration tests pass. Two-viewport owner browser passes. Rebuilt helper twice:
774483981ada57050779f1ee02ae70c5fd44e1ff006152399f214e63097c357a.
No device or running-service changes by code-lulu; this is a new review artifact.

Session overlay: /fast-pool/projects/lumenos-control-session-offline-20261221/lumenos-control-overlay.tar
245760 bytes, SHA-256 49bbc0b8f331b26336f279c720cc9fa58cc82c451812bbf05a43377e0b2975a5.

## OpenAPI + regions proposal (20261221T152141-6376fd28)

Public /openapi.json now provides OpenAPI3.1 with the exact canonical Display schema,
Notify constraint, bearer security/scopes, idempotency headers and real error shape.
Pure offline generation supplies the installed JSON. Every registered HTTPS route
(including HEAD) is covered against the actual router; private Unix routes appear
only under explicitly non-LAN extension metadata. No owner cookie/PAM permission
is conferred by docs. The owner page, agent guide, setup block and /v1/state docs
link both skill and OpenAPI, relative to this device's verified origin. No key in
any documentation/URL/setup block.80 control tests run,3 optional skips;94 image/
integration pass; owner browser passes2 sizes with both URLs and secret-free copy.
No external OpenAPI validator was installed; canonical-schema and live-route tests
are the checks performed here.

The new three-region layout is proposed separately in docs/display-regions-v2-proposal.md:
newest foreground wins with retirement, no stale queue;half alias->card;stage consumes
Main+Footer,compact Header;toasts separate<=3. It is NOT implemented or falsely
advertised in public docs yet. Claude owns the updated brief/idle renderer work.
No renderer or device changes by code-lulu.

OpenAPI overlay: /fast-pool/projects/lumenos-control-openapi-offline-20261221/lumenos-control-overlay.tar
378880 bytes, SHA-256 fc954f251211fe044a5de002fc62d94cff844dfd180a85c7098145679dca35c1.

## Contention / upgrade follow-up (20261221T152816-e7be3213)

1. Anonymous-lane denial can be indefinite with no live session; docs now say it
plainly and give trusted-local isolation/admin recovery, no unreviewed physical
button or recently-seen-IP authentication bypass.
2. Root permit is explicitly shared per account generation, rolling24h extended
by any successful password check, not session-bound/not revoked by logout. Web
session expiry is separate. Permit still only selects an independently throttled
lane and never replaces password/PAM authentication.
3. Gate/permit acquisition now blocks/retries EINTR under a10s process alarm
(the socket timeout alone did not cover locks). Unit RuntimeMaxSec15 remains a
backstop. Production refreshes boot time after acquiring the lock; native fork/
pipe tests prove gate EX, permit SH and permit EX contention wait and succeed,
not false password failure/fallthrough. Internal lock/write errors give unavailable,
not a bad-password verdict. Native -Wall/-Wextra/-Werror/-fanalyzer is clean.
4. preinstall-check.py is stdlib-only, read-only and packaged with shared config_policy.py.
Run from NEW reviewed overlay before stopping/copying; nonzero leaves r2 alone.
Checks shape/network/bind/origin/paths, not live IP/TLS/PAM/sandbox qualification.
Runtime uses that same policy. Tests cover refused old ranges, mismatched port,
links/duplicates, no mutation and startup with -I -S/no site packages. README says
replace helper/Python/static/units together with socket/helper instances stopped;
old helper cannot understand new P protocol.
5. Successful login evicts the oldest owner session at16; wrong password cannot
remove one, and audit commits before session-map changes. Valid owner attempts skip
anonymous soft delay. Missing skill returns explicit503 documentation_unavailable.

87 control tests run,3 optional skips;94 image/integration pass;two-viewport owner
browser passes. Helper twice identical:1edc47eff3b3ed934b5014e3b8716901ebad1e3711680bc8874075ee57764ff3.
No real PAM/device/account/service actions. r2 remains untouched by this work.

Upgrade/locks overlay: /fast-pool/projects/lumenos-control-upgrade-offline-20261221/lumenos-control-overlay.tar
389120 bytes, SHA-256 86bde94a6e6dfbe6865f9dea357c2b63febdffaaf0024108a700c63a4da712a5.
