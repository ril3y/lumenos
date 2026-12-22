# lumenos-control: owner website and agent API

2026-12-21. **Design and offline contracts; not deployed.** Extends
[the agent API](mirror-agent-api-v1.md). Incorporates Riley's decisions in Claude's
1f4a5c9/e0d8b52: one control service, existing Mirror account password, keys created
on the owner page, answers shown on screen only, **no text-to-speech**.

## One product, separate authorities

`lumenos-control` owns one HTTPS listener (proposed unprivileged port8443, QR includes it),
one configuration/job model and one metadata audit. "One service" must not mean a root
HTTP process or interchangeable human/agent credentials:

| Boundary | Identity and permitted work |
|---|---|
| `/owner/` static assets + `/owner/v1/*` | Image-owned owner website, PAM-derived session, CSRF; configure, keys, signed jobs |
| `/v1/*` | Hashed scoped bearer grants; agent display/state/request operations only |
| `/run/lumenos-control/voice.sock` | Dedicated voice UID, transcript-only contract |
| Local face bridge | Separate read-only card/status channel plus fixed dismiss operation |
| `/run/lumenos-control-helper/control` | Root-owned narrow PAM/config/job broker; only kernel-authenticated control UID |

The web process is the dedicated `lumenos-control` user, not `mirror`, root or a member of
`shadow`, audio/video/render/input. It has no device filesystem or generic command access.
The root helper has no TCP listener, never takes shell commands, filenames, destination
paths, unit names or download URLs from a client, and independently validates operation,
session grant, revision and payload. Unix peer credentials come from SO_PEERCRED, never JSON.
The prototype injects these boundaries for testing; it is not proof of a real helper.

**Owner assets ship in the image**, not in an independently updated kiosk-app bundle.
Existing `settings.html` widgets can be reused as source, but not as an authentication or
write-authority boundary. Kiosk/signed apps keep the existing loopback origin or another
separate app origin; do not load them in the owner origin, iframe them there, or expose
the privileged writer through the kiosk server. No third-party scripts/CDNs or agent
content in the owner page. Use a restrictive CSP, frame-ancestors none, no inline/eval,
exact Host checks, no CORS, and no owner token/cookie on agent routes. Agent input cannot
impersonate native status or an approval prompt. Reject requests carrying both auth realms.

## PAM versus a separate admin password

**Use PAM and the existing password by default**, matching Riley's request. A second
password adds recovery/synchronization complexity. Keep the web login a deliberately
separate authentication service:

* Fixed local account `mirror` (resolve account, no numeric UID constant). No root or
  arbitrary username login. Dedicated root-owned `/etc/pam.d/lumenos-control`, reviewed
  local auth/account modules. Call pam_authenticate with null passwords disallowed,
  then pam_acct_mgmt; locked/expired/denied/PAM error means no session.
* Do **not** include the full `login`/`sshd` session stack or call pam_open_session. No
  PAM shell, user session, capabilities, homedir side effects or SSH setting changes.
  SSH may use keys only while the account password still authenticates the owner page;
  web login never enables SSH password authentication.
* The web user does not read `/etc/shadow`. The root helper performs bounded PAM work;
  passwords travel only in the verified HTTPS body then the private Unix exchange,
  never argv/env, a file, audit, crash diagnostic or browser storage. Bound password
  UTF-8 length128 bytes, body size and concurrent auth workers; zero retained buffers
  where practical, no false guarantee that Python strings are securely erased.
* Service-specific temporary backoff and global/per-peer auth limits. Do not let LAN
  guesses permanently lock the Unix account or SSH recovery via shared pam_faillock
  policy. Generic failure text; max2 auth workers,10s helper deadline,6 attempts/minute
  globally plus per-peer budget, capped temporary backoff. Physical disable/recovery
  remains available during a network login flood.
* PAM/account password changes invalidate owner sessions via helper-maintained account
  generation, including changes made through SSH. Agent grants are separate credentials;
  the owner can revoke all explicitly. No default admin password, fallback bypass or
  automatic password reset. If password login is intentionally disabled/expired, repair
  it through authorized local/SSH recovery; don't silently create an alternate web account.

## Sessions, CSRF and exact re-authentication

`POST /owner/v1/session` is JSON-only, exact Origin, fixed account + password. Return a
new random session in `__Host-lumenos=<opaque>; Secure; HttpOnly; SameSite=Strict; Path=/`
(no Domain) and a per-session CSRF token in the no-store response. Login requires a
same-origin form/bootstrap request; reject cross-origin login to prevent login CSRF.
Use X-CSRF-Token for **every** mutation including logout, re-auth, key creation/revoke,
settings, app and update actions. SameSite is additional protection, not the CSRF scheme.
Rotate credentials on login and invalidate on account changes; re-auth issues a one-use
intent rather than raising the session privilege. Sessions are memory-only, idle15min and absolute8h by monotonic
time, invalidated on logout, account change, helper/control restart or remote-disable.
Responses containing settings, credentials, jobs and errors are Cache-Control:no-store.
Passwords and API keys never enter localStorage, logs, query strings or UI analytics.

Sensitive mutations first show an exact plan and request the password again:

```json
{"operation":"updates.apply","payload":{"component":"ui","manifest_sha256":"64hex"}}
```

Root helper validates it against current trusted state/catalog, authenticates and checks
the account, then issues a one-use60s intent bound to session/boot, operation, canonical
payload and relevant config/catalog revision. Executing another operation, different
payload/revision or stale intent is refused. No reusable "admin=true"/"reauthenticated"
flag or generic5min root window. Consumption and job acceptance are transactional;
unproven attempts never become success. A root-side session capability is opaque and
helper-issued; the web process cannot invent approval by supplying a boolean.

Re-auth required: Wi-Fi change, Add agent/scope expansion, installing/enabling newly fetched
apps, applying OS/UI updates, remote disable and trust/key changes. Ordinary display/location
edits need a valid session+CSRF. Grant revoke is immediate session+CSRF (don't delay emergency
revocation waiting for a password). Trust rotation/re-enabling remote access after disable
needs the physical/SSH recovery path, not an API hidden behind the disabled listener.

## Browser HTTPS onboarding: what the QR can and cannot do

One per-install device certificate/key, never a key baked into the generic image. Prefer
generation on first boot with an established TLS library; private key stays on the Mirror
in a helper/control-owned private directory. Stable install hostname in SAN, unique host
name when several Mirrors exist. Use the hostname across DHCP changes; don't promise
arbitrary IP URLs work unless the certificate SAN actually covers that address.

Do not generate a one-year certificate relative to the Mirror's1970 boot clock. For new
installs, bind a public installation-time UTC anchor into the authenticated composition
handoff and use the standard TLS library's explicit validity inputs (small clock-skew
margin, documented lifetime). This allows first certificate generation without a WAN
dependency while leaving the private key on the device. Trusted NTP may supply the time
when available. Existing installs without a trustworthy anchor need synchronized time
or an explicit pinned-SSH/physical recovery flow before initial certificate creation;
no anonymous LAN clock-setting endpoint. This provisioning-field integration is planned,
not present today. Certificate time anchoring does not make the live wall clock trusted
for expiring API grants. An existing valid certificate can be served while a reboot's
clock is still synchronizing; remote clients validate its dates against their own clocks.

**Fingerprint/QR is verification material, not automatic browser trust.** The initial
browser will warn for self-signed TLS. Before entering the reused SSH password, the owner
must compare the certificate fingerprint to authenticated out-of-band material, then use
that platform's trust import/verified exception mechanism. Some platforms make this hard;
the product must explain the real steps, not train owners to click through arbitrary
certificate warnings. A QR cannot change an OS/browser trust store. A private device CA
would also require owner trust enrollment and has a broader trust trade-off; don't install
one silently or introduce a cloud service just to hide the warning.

If generated at first boot, lemonshatter **cannot know the fingerprint at flash completion**.
Its handoff reads the public certificate through the existing **pinned SSH host identity**
(no accept-new/TOFU), validates the installed device and shows the exact HTTPS URL/fingerprint/QR.
If the device is offline or SSH is not yet up, say "Settings certificate not available yet"
with retry/local-face instructions; never invent a fingerprint or imply verification passed.
Alternative: provision a fresh per-install cert during composition and pin it in the handoff;
that adds private-key custody and should be a separate reviewed decision. Certificate
renewal/reset has a verified continuity/re-enrollment flow; unexpected changes are not ignored.

HTTPS-only by default. An optional HTTP GET redirect may point only to a fixed canonical
HTTPS origin; it never serves/forms/accepts credentials or APIs and never trusts Host to
construct a redirect. QR/bookmark is the HTTPS URL. No HSTS preload/public DNS assumptions
for .local. Browser support and trust onboarding need actual desktop/phone testing.

## LAN and bootstrap

Owner website is reachable **before any agent keys exist** when remote settings is enabled;
the earlier closed-until-pairing agent-listener plan is superseded. Agent API returns401
without a grant. Install creates the account password, not a default key. An explicit
installer preference controls remote settings; no unadvertised open access point or public
listener. Bind only configured active LAN addresses/interfaces; validate actual socket
peers against configured RFC1918/ULA/link-local prefixes, not proxy headers. Include IPv6
policy and DHCP changes; an address is not an authentication credential. No UPnP, automatic
port forwarding, reverse tunnel or trusting arbitrary reverse proxies.

The bottom-button hold or authorized lemonshatter/SSH operation can disable the control
listener. It cancels sessions/pending approvals and requests, removes sensitive cards,
and refuses new voice-to-agent handoffs. The kiosk and essential local login/networking
remain usable. No remote request can re-enable an off listener. Socket/service startup
must not block boot or require the WAN/NTP; time-dependent operations degrade explicitly.

## Website pages and real persistence

| Page | State and actions |
|---|---|
| Overview | Installed versions/layout, network status, remote-control state, job status; no secrets |
| Display & schedule | Quiet hours, units, style, wordmark, idle time; only capabilities actually enforced |
| Weather & tides | Resolve/select place/station, save validated values, data freshness and failures |
| Voice | Off by default, reviewed installed wake models, target agent and microphone permission/status; screen answers only |
| Network | Read current connection; plan Wi-Fi change, re-auth and explicit cutover/recovery warning |
| Apps | Signed catalog, installed/enabled components, declared capabilities; install/enable/disable jobs |
| Agents | Create/show-once key+QR, exact scopes, optional expiry, target agent, usage, revoke/remove |
| Updates | Supported OS/UI channels, signed candidate identity, check/apply/rollback jobs, recovery state |

`GET /owner/v1/settings` returns `{schema:1,revision,capabilities,settings}`. Replace current
preview `fetch('save').catch(()=>{})` with an explicit versioned write and response handling.
`PUT /owner/v1/settings` uses If-Match/revision, exact namespace schema and session+CSRF;
writer checks current on-disk revision under its own lock, writes/fsyncs/renames/fsyncs
parent, returns new revision plus read-back/applied status. Two tabs racing get409, not
silent overwrite. Controls show Saving/Saved/Failed and **never** claim localStorage means
the Mirror saved it. Preview localStorage is explicitly preview-only, no production source
of truth. Unsupported night-clock/manual-wake/gesture fields show Unsupported/disabled,
not an enabled-but-unenforced toggle. A schema migration cannot silently reset settings.

Writer owns fixed targets and typed operations: `settings.replace`, `location.replace`,
`voice.configure`, NetworkManager checkpointed Wi-Fi plan/confirm/rollback, grant mutations,
signed catalog actions and signed updater jobs. No caller chooses paths/modes/uids, D-Bus
method names, service names, filesystem images or shell arguments. Location reads must
refresh after write; existing conditions process reads its config once, so saving alone
is insufficient. Use a fixed restart/reload action only for the affected service. User
feedback distinguishes configured versus fresh weather data. Preserve login/network setup
if optional weather/voice service validation or restart fails.

Wi-Fi cutover is asynchronous with a NetworkManager checkpoint and timed rollback, not
blindly overwriting profiles then dropping the only connection. Show old/new network,
SSID and recovery instructions before re-auth. Helper manages fixed mode0600 profiles,
never returns passphrases, and confirms success only after a new owner connection/explicit
confirmation; otherwise rollback. No API ability to modify arbitrary system connections.

## Updates and apps

POST check/apply actions return202 +job id; GET status streams bounded progress/heartbeat
and typed terminal result. Root helper launches only the existing fixed verifier/updater
with allowlisted component ids, comparing the displayed signed manifest/catalog hash
before acceptance. No arbitrary URLs, key replacement, tar upload, executable/command
or shell plugin API. Maintain existing signature, extraction, locking, health-check and
rollback checks; don't fork a second updater. Network/catalog failure shows a retryable
error without replacing the running release. Disk full, lost connection, crash recovery
and rollback-failed remain explicit. An "uncertain" file/job outcome triggers read-back/
reconciliation; don't infer no write happened merely because the HTTP request failed.

OS update controls are capability/layout-dependent. A single-root install must not
pretend A/B or atomic OS update exists. Until the reviewed A/B path is actually supported,
show OS update unavailable with reinstall/recovery guidance; **no raw disk/env write from
the owner helper**. Existing signed UI update can be exposed independently.

"Apps" means reviewed signed UI components, not arbitrary programs. v1 can add/enable a
named component from the configured signed catalog, implemented through a verified UI
release containing that component. Do not imply the current updater's `ui` component
already provides a complete independent app package manager. If independently installed
components are added later, catalog/manifest must bind publisher, app id/version/hash,
platform API, dependencies, permissions, bounds and health/rollback policy. A valid
publisher signature is origin/integrity evidence, not a sandbox or a grant of root access.
Apps share only an unprivileged display API and their declared data; no owner cookies or
PAM/privileged-helper channel. Adding new app permissions requires owner consent.

## API key page

Owner creates name/scopes with fresh intent-bound re-auth. Return key text+QR **once**,
no-store, never in URL/download logs/storage; persist only hash/id/grants and metadata.
Show HTTPS base URL, certificate verification steps, fixed MCP config snippet pointing
to a private token file, copied-key warning, last-use time quality and revoke button.
Reissuing makes a new key; no "show key again". Agents never call an endpoint that mints
keys. Full client removal clears its content/requests. Existing bearer routes/scopes in
the agent document stay separate from owner routes.

Optional expiry: no-expiry is explicitly revocable; expiring keys require trusted clock
to create/use after reboot. While unsynchronized, fail closed for time-limited grants
with `clock_not_ready`, without blocking owner login, SSH or non-expiring grants. Same-boot
deadlines use monotonic elapsed time and cannot be extended by a backwards clock change.
Use null/"clock not synchronized" for creation/usage dates, never label1970 as a real date.

## Test-first evidence and remaining implementation

New owner-contract tests were written and observed failing before implementation. They
exercise fixed account, account policy, origin, cookie flags, no retained passwords/session
secrets, CSRF on writes, revision conflicts, one-use operation/payload/revision-bound re-auth,
expiry, account-change invalidation, logout, realm separation, root-operation allowlists
and write-failure handling. Fake PAM/writer only; **no real PAM, root/socket/network/filesystem
write, installed account or device action**. Model settings cover only units/idle-time;
full production namespaces, login throttling, root capabilities, durable transactions and
OS integrations remain implementation work. The separate host SDK/TLS adapter now has
local fixture coverage; see [zeus integration](hermes-zeus-integration.md). Don't deploy this model as an auth service.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_agent_*.py'
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_control_owner_contract.py
node --test tests/test_agent_face.cjs
```

Before packaging: fake-clock auth/backoff/flood tests, real local PAM helper tests under
isolated users (never the owner's account), helper peer/operation refusals, verified TLS
and cert/SAN/Host tests, cross-origin/login-CSRF/realm tests, disk-full/power-cut/revision
tests, NetworkManager checkpoint simulation, unsigned/tampered app/update refusal and
job reconciliation, browser screenshots at desktop/phone sizes, keyboard/focus/contrast,
installer pinned certificate handoff, and off-switch recovery. Device tests require
Riley's approval/presence; nothing is installed or published by this proposal.

References: [PAM authentication](https://man7.org/linux/man-pages/man3/pam_authenticate.3.html),
[PAM account policy](https://man7.org/linux/man-pages/man3/pam_acct_mgmt.3.html),
[OWASP sessions](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html),
[OWASP CSRF](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html),
[local certificate trust](https://caddyserver.com/docs/automatic-https).
