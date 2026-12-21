# Runnable control service — review checkpoint

This is a local implementation, not installed or enabled on a Mirror. `entry.py`
runs the HTTPS service as `lumenos-control`; PAM runs in a separate root,
socket-activated C helper. No arbitrary command/config/path, camera/audio capture,
update, app-install or native-player endpoint is exposed.

Routes:

- Owner page `/`; POST `/owner/login`, `/owner/logout`; GET `/owner/state`;
  PUT `/owner/settings` (revisioned units + requested idle timeout);
  POST `/owner/keys`, DELETE `/owner/keys/{id}`. Key changes recheck the password.
- Agent: POST `/v1/show`, `/v1/notify`, `/v1/clear`; DELETE `/v1/show/{id}`;
  GET `/v1/state`. Write POSTs need `Idempotency-Key`. Grants are cards:write and
  state:read; notify uses cards:write. Keys are shown once as text/QR, only SHA-256
  hashes persist. Optional expiry, created/last-used metadata and revocation are
  stored with FULL-synchronous SQLite. Audit rows exclude passwords, keys and
  card contents and are bounded to 2048 entries.
- Separate kernel-peer-checked Unix listener: GET `/display`, POST `/dismiss`.
  `lumenos-web` proxies only those paths to the face, and the face gets no LAN
  credentials. Dismissal carries the observed revision. Feed TTL is monotonic.
  Messages are volatile, namespaces are per key, revocation clears its messages.

The checked-in display schema comes from the UI's `schemas/display-v1.json`.
Both validators enforce byte/text/table bounds; neither fetches URLs. Image and
native playback capabilities are false in this checkpoint. The live core refuses image/gallery/media/audio with HTTP 422 capability_unavailable
before publication. Plain text and the restricted DOM markdown renderer are supported;
state lists both formats. Markdown creates text nodes/elements, never innerHTML. UI owner settings are
persisted and published to the kiosk; units are applied there. The idle timeout is
only a requested setting: physical backlight/dim integration is not implemented.
The page labels it accordingly. Updates/apps are visibly unavailable.

## Packaging / provisioning (image owner, after review)

1. Build the helper offline with `scripts/build-control-helper.py --output NEW_DIST
   --lib-dir IMAGE_ARM64_LIB_DIR --headers PAM_ABI_HEADERS`. The build freezes its
   inputs, checks ARM64 PIE/interpreter/dependencies and emits `helper-build.json`.
   It never executes the target ELF. Two local builds produced byte-identical
   helper SHA-256 `9b30151cfd4a9984512fa5bc9335abec11ba18e71147e01f855555d3f5e80761`.
2. Fresh-image builds require `--control-dist NEW_DIST` (or LUMENOS_CONTROL_DIST).
   The container maps it read-only. `image/prepare-control.py` validates the dist,
   installs the static files, auth socket and fast boot-timer activation links, and records exact hashes/modes
   in `/usr/share/lumenos/control-component.json`. The builder creates the service
   account with systemd-sysusers and declares python3-aiohttp, libpam0g and
   libpam-modules. API 2 advertisement and UI installation require that validated
   component. Without `/etc/lumenos/control.json`, the HTTPS unit does not start.
   The auth socket is local to the control UID. No per-unit secrets are baked in.
3. After trusted time is established, run `provision-tls.py --output NEW_DIR
   --hostname mirror.local --ip LAN_IP`. It refuses replacement and a 1970 clock,
   creates a unique key/cert, and prints its SHA-256 fingerprint. Install private
   key mode 0600, owned by the service, inside a private trusted directory.
   Do not regenerate on ordinary boots. Installer must deliver the fingerprint
   through its authenticated first-boot channel; a QR code is not browser trust.
4. Reserve the Mirror IP in DHCP (or provision a static address). Origin, bind and
   certificate SAN are deliberately fixed; an address change needs explicit config
   and certificate/owner-pin migration, not silent regeneration. There is no avahi
   dependency; the example uses the explicit LAN IP. Adapt `control.example.json` to the actual interface/address and subnet. Install
   root-owned, non-writable `/etc/lumenos/control.json`. HTTPS only, fixed Host and
   Origin, explicit LAN bind + peer subnet checks, no forwarded headers/CORS.
   Do not expose through a proxy or router port-forward.
5. Fresh images enable the socket and a 15-second boot timer; HTTPS remains
   condition-gated by root-provisioned control.json. The timer activates the service
   after network-online/time-sync without holding multi-user.target. For an existing
   dev image, enable/start the socket and timer only after Riley's review/approval. The
   normal web process refuses root. Account checks are fixed to `mirror`; no
   root password, PAM session, password change or shared SSH lockout stack.
   PAM authenticate + account management must both succeed; locked, empty or
   expired passwords refuse. Actual PAM and on-device account policy are NOT
   hardware-tested here. Root helper is compiled locally only, never run as root.

The Unix socket is under a non-group-writable service directory and permits the
Mirror user. Both sides verify SO_PEERCRED. Main daemon failure drops cards and
sessions; durable grants survive. The service does not authorize device writes.
Password attempts have independent per-peer web budgets (4 per 5 minutes) and a
bounded exponential shared failure delay (up to 2 seconds, no global token-bucket
lockout). The root helper separately serializes password checks and persists a
boot-local root-only failure counter with exponential cooldown up to 60 seconds,
including across helper restarts. Success resets failures; account/session-only
checks are not password guesses. A malicious peer can still cause bounded delay;
this is not an availability or password-strength guarantee. No SSH PAM lockout is
shared. Root helper capabilities/syscalls/network are restricted in its unit.
The constructor no longer refuses an older boot clock: /health and the static page
remain available, local TTL is monotonic, and clock-dependent authorization fails
closed with clock_not_synchronized until UTC recovers. No UTC rollback can revive
an expired key. No supervisor restart is needed to recover. A self-signed certificate
still needs an explicit owner trust step; the MCP client uses its pinned cert and
hostname verification. No `verify=False` or plaintext API fallback.

## Local tests

`python3 -m unittest discover -s tests -p 'test_control_runtime*.py'` uses injected
synthetic PAM and loopback HTTP/TLS/Unix fixtures. `python3 tests/control-site-browser.py`
walks login, key/QR/hide/revoke, settings and logout at two widths. Its browser-only
self-signed-fixture exception is never a service/client option. Separate real TLS
client test rejects an untrusted cert. `cc ... -lpam` compiles the helper with
warnings as errors. Kiosk proxy tests remain in `tests/test_web_kiosk.py`.

Transport docs: https://docs.aiohttp.org/en/stable/web_advanced.html
PAM APIs: https://man7.org/linux/man-pages/man3/pam_authenticate.3.html and
https://man7.org/linux/man-pages/man3/pam_acct_mgmt.3.html

Reading-size follow-up: owner settings now persist `textScale` as exactly 0.85,
1.0, 1.25 or 1.5; arbitrary values and booleans refuse. Missing old settings default
to 1. The UI applies it to its reading tokens. Table columns support
`{label,priority}` (integer 0–5, lower first); legacy strings normalize to priority
2. `LS_DISPLAY_UI=/ABS/UI_WORKTREE python3 -m unittest discover -s tests -p
 test_control_display_schema.py` replays all nine producer fixtures through the
actual JavaScript validator and checks byte-equal schema artifacts.

Placement defaults are ambient: notify→toast, video/media→stage, everything else
(including gallery/audio)→card. show/notify accept the named enum only; arbitrary
geometry refuses. Accepted responses report the normalized placement and state
advertises the supported placements. The kiosk stacks and measures ambient cards
inside the middle field and reports oldest evictions through its revision-bound
Unix dismissal path (now audited). MCP exposes optional named placement too.
For the Riley-present dev walkthrough use `host/demo-display.py` and
`host/DEV-CALLS.md` in the parent directory. No actual device calls were made here.

## Shared policy seam

`contract.DisplayCore` owns live validation, persisted grants, placement, TTL,
rate limits, idempotency, namespace ownership and audit (including refusals).
`runtime.Control` adds HTTP owner sessions and credential adapters. An adapter
maps an authenticated peer to an existing grant id; it cannot supply scopes.
The core rechecks revocation/expiry before every action, even a cached retry.
Owner and kiosk operations require separate opaque in-process principals; a
remote grant id cannot impersonate either. Future voice/BLE adapters must map
owner-approved identities to grants and call this same core. They are not shipped
here. `LegacyContract` / the compatibility `Contract` alias remain offline models,
not server authorization. No alternate daemon should be installed beside this one.

## First-boot password and local trust boundary

The generic image deliberately locks mirror. lemonshatter requires PASSWORD in
mirror-config.txt; mirror-firstboot.apply_config runs checked chpasswd for mirror
in critical provisioning. That is the same owner password used by PAM even when
SSH is subsequently configured for keys only. There is no default credential and
no owner login before that provisioning succeeds. The new regression pins this
existing producer/consumer path; no host account was modified to test it.

SO_PEERCRED protects the direct Unix socket and the root auth helper. The existing
lumenos-web TCP proxy on 127.0.0.1:8080 is a trusted-local desktop interface: **any
local UID able to reach that port can read/dismiss face messages through it**.
It does not authenticate a kiosk process. This checkpoint is not isolation for
untrusted local apps; do not expose that port on LAN or grant future app workers
access to the host loopback service. A separate app sandbox/adapter review must
close that boundary before third-party apps are enabled.

Main service uses its dedicated group, not mirror. The trusted mirror account is
added to the control group solely to traverse/read-write the private kiosk socket;
state/key files remain owner-only, and the PAM socket is mode0600, not group-open.
