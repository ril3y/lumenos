# Runnable control service — review checkpoint

This is a local implementation, not installed or enabled on a Mirror. `entry.py`
runs the HTTPS service as `lumenos-control`; PAM runs in a separate root,
socket-activated C helper. No arbitrary command/config/path, camera/audio capture,
app-install or native-player endpoint is exposed; updates run only as fixed root jobs
(see Owner Updates view).

Routes:

- Owner page `/`; POST `/owner/login`, `/owner/logout`; GET `/owner/state`;
  PUT `/owner/settings` (revisioned units + requested idle timeout);
  POST `/owner/keys`, DELETE `/owner/keys/{id}`. Key changes recheck the password.
- Owner face layout (`face.py`, contract `tests/fixtures/face/`): GET `/owner/face`
  (same-origin rule of `/owner/state`; resolved face, DEFAULT, catalog, newest-10
  history, preview slot, `warnings[]`); PUT `/owner/face` `{revision, face}`; POST
  `/owner/face/reset` `{revision}`, `/owner/face/revert` `{revision, to}`,
  `/owner/face/preview` `{face}` (unsaved draft on the glass for 120 s, one volatile
  slot; a successful save, reset or revert ends it) and `/owner/face/preview/clear` `{}`. Mutations need cookie + exact Origin +
  X-CSRF-Token, not password re-entry: history and reset make each change
  reversible. Refusals are `{"error": "face_*", "at": "containers[2].w"}`; a
  stale revision is 409 `face_revision_changed`. Ordinary containers may not
  overlap (`containers_overlap`); the agent and toast slots and `keep-clear` guides
  may. A container crossing a keep-clear guide is only a warning
  (`keep_clear_crossed`). The face has its own revision and SQLite table, so
  settings saves never conflict with layout saves; audit rows carry revision
  numbers, never document contents. The editor is part of the owner site bundle
  (`/app.js`, `/app.css`, built from `site-src/`); the shared model `/face-model.js`
  is served from `site/` unchanged. The web icon (`/icon.svg`, `/icon-180.png`, and a
  32x32 PNG at `/favicon.ico`) is made by `site-src/icon/build-icons.sh`. The owner font `/manrope.woff2` ships with its
  copyright and SIL OFL 1.1 notice `site/manrope-OFL.txt` (served as `/manrope-OFL.txt`
  and listed in the staged component receipt).
- Owner camera live view "Look in" (`camera_view.py`): POST `/owner/camera/view`
  -> `{view, lease_s: 6, max_s: 600}`; GET `/owner/camera/view/{view}/stream`
  (`multipart/x-mixed-replace; boundary=lumenosframe`, JPEG parts); POST
  `.../renew` -> `{lease_s: 6}` and `.../stop` -> `{stopped: true}`. Owner session
  only (start: cookie + account check + Origin + CSRF; renew and stop: cookie +
  Origin + CSRF, and a renew repeats the account check once it is 1.5 s old; pictures stop 6 s after the start of the last account check whatever renews arrive, so a
  changed password ends the view within the lease; the stream: the same-origin
  rule and the session that started it). The camera is never viewed
  without the sign: the platform card "Camera is being viewed" (publisher
  `platform_camera`, not dismissible) must be confirmed by the renderer's receipt
  and then given 0.6 s to finish fading in (with privacy, receipt, awake and session
  checked again) before the helper socket `/run/lumenos-control-camera.sock` is
  connected; the face's Sleep hours do not refuse a view (owner decision
  2027-01-01, "asleep is for the display"): the wake feed is an **owner wake**, the
  shared dim policy lights the screen at full for it (`ownerWake: "camera-view"`
  beside the unchanged `off` Sleep frame), the sign is proven exactly as in the day,
  and when the feed stops the Sleep window applies again by itself (the face rules
  are never touched); `display_asleep` now only means the screen never became known
  lit. Only the camera view counts an owner-woken screen as lit
  (`indicator.known_awake(owner_wake=True)`): `display_awake`, voice, the microphone
  indicator and apps keep the Sleep answer, and cards, apps and motion still do not
  wake a sleeping screen. Intent is not light: every view, day or night, also
  needs **applied evidence**, the root dimmer's read-back record
  `/run/lumenos/backlight.json` (`indicator.PanelState`: root-owned, this boot,
  at most 3 s old, `bl_power` on and brightness read back at the full level).
  The helper is connected only after the sign's receipt and that record have held
  together for 0.6 s (the settle counts from when both are there, within the 8 s
  wait); without it the start is refused with `display_asleep`, and a view ends
  with `display_asleep` when it is lost. The record exists only while
  `lumenos-dim.service` runs. `camera_view.py owner_wake_refusal()` is the one place
  that decides whether an owner view may wake the screen (today: yes once camera
  privacy allows; a later do-not-disturb refuses there with its own code, before
  feed, sign or helper). `/owner/state` carries `display_sleep_hours` (the Sleep
  window has the screen off now; false when unknown) so the Look in page can say
  beforehand that looking in wakes the screen; it only chooses words. The
  receipt and the known-awake display are checked again before every frame. Refusals
  are 409 `privacy_camera_blocked` (only on a clear answer from the privacy helper;
  no answer is `camera_unavailable`), `camera_view_busy`, `display_asleep`,
  `camera_sign_not_visible`, `camera_unavailable`; an unknown or ended view is 404
  `camera_view_gone` (with `reason` for the session that started it). One view, one
  stream, 600 s at most, a 6 s lease the page renews; the latest frame only, in
  memory; nothing is recorded or stored. While a view is starting or held control
  writes the wake feed `/run/lumenos-control/camera-view.json` each second
  (`{schema:1, boot_id, generation, seq, mono_ms, valid_for_ms:3000, view:true}`,
  `face_sleep.AtomicFeed`; `seq` is one counter for the life of the process) and
  keeps writing it until the sign is gone; the dimmer lights the screen from it.
  Every end closes the helper socket and audits `camera.view.end` with the reason.
  The sign outlasts the camera: from the first attempt to connect the helper, any
  end leaves the sign up 3 s more while the helper stops ffmpeg. Blocking the camera
  on the Privacy page ends the view at once; a replaced or dismissed sign ends it
  without waiting for the 0.5 s custody poll; control's own look at the privacy
  gate is a 15 s backstop (the helper reads the gate every 0.5 s). Privacy Block
  also stops running `lumenos-control-camera@*.service` instances, and the staged
  drop-in keeps systemd from starting one while the camera is blocked.
  `/owner/state` `capabilities.camera_view` is true.
- Agent: POST `/v1/show`, `/v1/notify`, `/v1/clear`; DELETE `/v1/show/{id}`;
  GET `/v1/state`. Write POSTs need `Idempotency-Key`. Grants are cards:write and
  state:read; notify uses cards:write. Keys are shown once as text/QR, only SHA-256
  hashes persist. Optional expiry, created/last-used metadata and revocation are
  stored with FULL-synchronous SQLite. Audit rows exclude passwords, keys and
  card contents and are bounded to 2048 entries.
- Separate kernel-peer-checked Unix listener: GET `/display` (now with
  `face_tag`, `r<revision>` or `p<seq>` while a preview is active), GET `/face`
  (`{tag, face, expires_in_ms}`: remaining preview lifetime in ms, 1..120000, from the
  preview's monotonic clock for a `p` tag, `null` for a stored `r` tag; repeated reads
  never renew a preview, and `p` numbering starts from a per-process random base so tags
  do not repeat across daemon restarts), POST `/dismiss`. `lumenos-web` proxies only those paths to the
  face (`/api/display`, `/api/face` with the same Host check and a 64 KiB cap,
  `/api/display/dismiss`), and the face gets no LAN credentials. Dismissal carries the observed revision. Feed TTL is monotonic.
  Messages are volatile, namespaces are per key, revocation clears its messages.

The checked-in display schema comes from the UI's `schemas/display-v1.json`.
Both validators enforce byte/text/table bounds; neither fetches URLs. Image and
native playback capabilities are false in this checkpoint. The live core refuses image/gallery/media/audio with HTTP 422 capability_unavailable
before publication. Plain text and the restricted DOM markdown renderer are supported;
state lists both formats. Markdown creates text nodes/elements, never innerHTML. UI owner settings are
persisted and published to the kiosk; units are applied there. The idle timeout is
only a requested setting: physical backlight/dim integration is not implemented.
The page labels it accordingly. Apps are visibly unavailable.

## Packaging / provisioning (image owner, after review)

1. Build the helper offline with `scripts/build-control-helper.py --output NEW_DIST
   --lib-dir IMAGE_ARM64_LIB_DIR --headers PAM_ABI_HEADERS`. The build freezes its
   inputs, checks ARM64 PIE/interpreter/dependencies and emits `helper-build.json`.
   It never executes the target ELF. Two local builds produced byte-identical
   helper SHA-256 `1edc47eff3b3ed934b5014e3b8716901ebad1e3711680bc8874075ee57764ff3`.
2. Fresh-image builds require `--control-dist NEW_DIST` (or LUMENOS_CONTROL_DIST).
   The container maps it read-only. `image/prepare-control.py` validates the dist,
   installs the static files, auth socket and fast boot-timer activation links, and records exact hashes/modes
   in `/usr/share/lumenos/control-component.json`. The builder creates the service
   account with systemd-sysusers and declares python3-aiohttp, libpam0g and
   libpam-modules. API 2 and API 3 (face delivery: `GET /face`, `face_tag`)
   advertisement and UI installation require that validated component; its receipt
   records `platform_api: 3` and `serves_ui_api: [2, 3]`. Without `/etc/lumenos/control.json`, the HTTPS unit does not start.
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
including across helper restarts. A root-issued, account-generation-bound permit
from a successful password check gives an existing owner session an independent,
still-throttled lane. Anonymous failures cannot spend that lane. The permit remains
in the web process only, never in browser/API results; no client flag bypasses PAM.
Without a live owner session, an anonymous attacker winning one slot each cooldown
can deny new owner sign-in indefinitely (including after reboot/restart/password
change or session expiry). IPv6 address churn defeats an aggregate per-IP identity
assumption. This is a known account-level availability limit, not merely a bounded
wait and not a promise of no account lockout. Success resets the selected lane; account/session-only
checks are not password guesses. An existing valid owner session has a separate lane; a new owner session does not.
This is not an availability or password-strength guarantee. No SSH PAM lockout is
shared. Root helper capabilities/syscalls/network are restricted in its unit.
Peer tables are separately bounded LRU partitions (requests, anonymous passwords,
owner passwords), not entries in the durable-grant rate table. Address churn cannot
consume or reset a grant budget. The constructor no longer refuses an older boot clock: /health and the static page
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
advertises toast/card/stage with half as a deprecated card alias. Regions-v2 keeps
one foreground: newest acceptance retires the previous one atomically with audit,
including another publisher's foreground. Clear, expiry or an idempotent retry
cannot resurrect it. This is owner display policy, not cross-publisher DELETE.
At most three toasts have an independent reserved lane; attention orders only
toasts. Stage uses Main+Footer with a compact clock/weather Header. The kiosk
reports X-LumenOS-Layout: regions-v2 through the trusted local web bridge; state
advertises that layout only for a fresh matching heartbeat. Old renderer heartbeats
clear the advertisement. The existing trusted-local HTTP limitation still applies.
MCP exposes optional named placement too.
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

## Network scope and manual dev installation

This release supports only explicitly configured subnets inside loopback, RFC1918,
IPv4 link-local, IPv6 ULA or IPv6 link-local. Tailscale/CGNAT 100.64/10 and global
IPv6 are **not supported** by this profile. Configuration admission now refuses
unsupported ranges with unsupported_network_range before starting a listener;
this matches the coarse systemd IP allowlist. A later overlay-network feature
must update both policy and sandbox, not just change networks in JSON.

After review and owner-approved copying of payload/dependencies/config, run as an
operator (these commands have not been run by code-lulu):

```sh
sudo systemd-sysusers /usr/lib/sysusers.d/lumenos-control.conf
sudo systemctl daemon-reload
sudo systemctl restart lumenos-web.service
sudo systemctl enable --now lumenos-control-auth.socket lumenos-control-networks.socket lumenos-control.timer lumenos-control-bootstrap.timer
```

The web restart loads mirror's new supplementary group. The service has no Install
section: enable the socket and both timers. Fresh provisioning requests the
service once when ready. For a manually provisioned endpoint, an explicit
`systemctl start lumenos-control.service` is also supported; discovery/SAN
publication is not a prerequisite for an existing configuration.

## Exceptional clock recovery (root operator only)

A mistaken future clock can persist a high-water mark. There is deliberately no
HTTP reset. First establish the correct UTC with trusted NTP; check
`timedatectl show --property=NTPSynchronized --value` says yes and inspect the date.
Stop the timer and daemon, and verify no lumenos-control process remains. As the
service user, make a private SQLite backup, then in one transaction delete **all
keys and the metadata high-water row**, and append an owner-clock-recovery audit
event with the corrected time. Restart the timer/service, sign in with the Mirror
password and issue new agent keys. Do not merely lower metadata while retaining
keys: recovery must not revive a key that was previously treated as expired.
A root-assisted example (run only after the checks and explicit owner approval):

```sh
for unit in lumenos-control-bootstrap.timer lumenos-control-bootstrap.service; do
  if systemctl cat "$unit" >/dev/null 2>&1; then sudo systemctl stop "$unit"; fi
done
sudo systemctl stop lumenos-control.timer lumenos-control.service
sudo -u lumenos-control /usr/bin/python3 -I - <<'PY'
import os, sqlite3, time
from pathlib import Path
state=Path('/var/lib/lumenos-control')
now=time.time()
assert now>=1767225600, 'correct trusted time first'
backup=state/('control.sqlite.clock-recovery-'+str(time.time_ns()))
fd=os.open(backup,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
os.close(fd)
source=sqlite3.connect(state/'control.sqlite')
target=sqlite3.connect(backup)
source.backup(target);target.close()
backup_fd=os.open(backup,os.O_RDONLY|os.O_NOFOLLOW)
os.fsync(backup_fd);os.close(backup_fd)
parent_fd=os.open(state,os.O_RDONLY|os.O_DIRECTORY)
os.fsync(parent_fd);os.close(parent_fd)
with source:
    source.execute('DELETE FROM keys')
    source.execute('DELETE FROM metadata')
    source.execute('INSERT INTO audit(ts,event,subject) VALUES(?,?,?)',
                   (now,'owner.clock-recovery','all agent keys revoked'))
source.close()
PY
sudo systemctl start lumenos-control.timer lumenos-control.service
```

This is an exceptional, destructive-to-grants operator procedure, not a background
repair or a command for an agent to execute during a running job. The backup
contains sensitive key metadata and stays private. Owner sessions and cards are
volatile and disappear when the daemon stops.

The low-level stage-control.py receipt says staged-not-enabled because that tool
creates no links. image/prepare-control.py emits the distinct installed receipt
and adds socket/timer links. The shipped image overlay carries only the installed
receipt. An always-running source test validates link targets without an ARM64
dist; exact installed-role replay additionally requires LS_CONTROL_DIST and is
mandatory for the review/package command, not an implied default-test result.

## Public agent instructions and owner setup

GET /agent/skill.md serves the exact shipped canonical Mirror skill as
text/markdown; charset=utf-8. GET /agent/ is a short guide. Both are unauthenticated
but retain the same Host, LAN peer and request limits; neither contains secrets.
The skill is packaged in the validated static component, not fetched from a remote
repository at runtime. /v1/state adds the origin-bound docs.skill URL at the HTTPS
adapter, leaving the core independent of HTTP addresses.

The owner page links these instructions and, beside each one-time key/QR, offers a
copyable agent setup block: device-origin base_url, certificate SHA-256, skill_url,
private token-file guidance and nested mcp_client_config. The block never contains
the key. The owner saves the separate key in a mode-0600 host file and verifies the
certificate through the trusted channel. URLs/docs never carry credentials; reading
the instructions does not authorize registration or device changes.

## Session resume on reload

The browser first fetches GET /owner/state and restores a live session before
showing the sign-in form. This cookie-authenticated route requires exact Host
plus exact Origin, or absent Origin with Sec-Fetch-Site:same-origin. No CORS,
no-store, and the ordinary PAM account-generation check still apply. It returns a
CSRF token derived with the process-random HMAC-SHA256 secret and the HttpOnly
session cookie. A reload recovers the same binding without storing credentials
or CSRF in localStorage. A different session has a different token; logout and
account changes invalidate it. The server does not persist owner sessions.

Home-device policy is now 12 hours idle and 24 hours absolute. Browser-close may
clear its session cookie; daemon restart always ends sessions. Key create/revoke
still require password re-entry, and root permits use a rolling account-level lease; see below.
This is not a password-free key-management session. The UI hides the login form
while checking the cookie, then either restores Settings or gives the sign-in
reason; a lost one-time key is never recovered on reload.

GET /openapi.json is public under the same Host/LAN checks. OpenAPI3.1 uses the
canonical display-v1.json verbatim in its Display component, with Notify constraining
the same schema. It documents bearer scopes, Idempotency-Key, error envelope and
all registered HTTPS routes, including automatic HEAD. Owner-cookie/CSRF routes
are clearly separate from agent permissions. Kernel-UID Unix routes appear only as
x-local-unix-routes metadata, never LAN paths. A live-router enumeration test fails
on an undocumented or nonexistent route, and package tests compare embedded schema
bytes. Build staging generates the JSON; there is no separately maintained request
schema copy. /v1/state docs and owner setup include both skill and OpenAPI URLs.

## Shared permit and anonymous-lane availability limits

The root permit is shared by the account-file generation, **not bound to one web
session**. Every successful password authentication extends that permit's expiry
by 24 hours; logout removes the web session's access to it but does not revoke the
shared root permit. Other live sessions can keep it current. It is private to the
service/root helper, never returned to a browser/agent, and always requires another
password/PAM check. The owner lane is independently throttled; it is not a bypass.
Web sessions still have their own 12h idle/24h absolute limits and account checks.

If no live session survives, an unauthenticated attacker can keep winning the
anonymous lane and deny sign-in indefinitely. There is no unreviewed bottom-button
or trusted-IP bypass. Recovery requires a trusted local administrator to first
isolate hostile LAN requests while retaining their trusted admin access, then wait
out the cooldown/sign in. Root may instead stop the daemon, socket and helper
instances and reset only the known boot-local limiter files while isolated. Do
not repeatedly reset them with the attacker still connected. No physical recovery
path has been implemented or tested on the Mirror by this work.

## In-place upgrade precheck and coordinated replacement

### Allowed networks and recovery

The owner can use System → Allowed networks to add or remove one local address or CIDR.
GET `/owner/networks` shows the requesting peer and entries protected by the peer or
the Mirror’s bind address. POST `/owner/networks` requires the current revision,
owner password, session, Origin and CSRF. The fixed `networks-helper.py` runs through
`lumenos-control-networks.socket` and `lumenos-control-networks@.service`.
Control keeps serving the last validated list during a read failure and refuses edits
until a fresh read succeeds. A control restart still requires a valid file.

The helper syncs the original bytes to `/etc/lumenos/control.json.previous` before
replacing `control.json`. Both use mode 0644 and root ownership with the default
group. For recovery over SSH or console, check that the previous list admits the
recovery client and the LAN, validate the backup with preinstall-check.py, then
restore it atomically while control is stopped. A restore can reopen removed access.
The backup is one generation deep. See [Allowed networks](../../../docs/allowed-networks.md).

Before stopping or replacing the working installation, run the NEW reviewed
candidate's dependency-free config gate (root-owned existing config required):

```sh
sudo /usr/bin/python3 -I /ABS/REVIEWED/OVERLAY/usr/local/lib/lumenos-control/preinstall-check.py --config /etc/lumenos/control.json
```

A nonzero result aborts installation and leaves r2 running. This checks config
shape, admitted networks, bind/origin/port and absolute paths; it does not qualify
assigned IP, TLS, PAM or unit sandbox. It does not import aiohttp, connect to a
listener or write anything. Runtime imports the same config policy.

Replace **helper, Python/static payload and units as one reviewed set**. New Python
uses P<permit> against the helper; an old helper refuses that protocol and gives
empty replies/503. Do not update just Python over a live old helper. After precheck,
use the following operator commands with reviewed paths. These commands are
instructions, not actions run by code-lulu. Run them in a root shell; the candidate
has already been unpacked into CANDIDATE and its archive hash checked.

```sh
set -eu
CANDIDATE=/ABS/REVIEWED/OVERLAY
ARCHIVE=/ABS/REVIEWED/lumenos-control-overlay.tar
BRIDGE=/ABS/REVIEWED/lumenos-web
BACKUP=/var/backups/lumenos-control-before-upgrade
/usr/bin/python3 -I "$CANDIDATE/usr/local/lib/lumenos-control/preinstall-check.py" --config /etc/lumenos/control.json
# Continue only if the precheck exits zero and reports ready:true.
mkdir -m 0700 "$BACKUP"
# Preserve the presence/absence of bootstrap units and their enable link exactly.
: >"$BACKUP/bootstrap.list"
for path in etc/systemd/system/lumenos-control-networks.socket \
  etc/systemd/system/lumenos-control-networks@.service \
  etc/systemd/system/sockets.target.wants/lumenos-control-networks.socket \
  etc/systemd/system/lumenos-control-bootstrap.service \
  etc/systemd/system/lumenos-control-bootstrap.timer \
  etc/systemd/system/timers.target.wants/lumenos-control-bootstrap.timer; do
  if [ -e "/$path" ] || [ -L "/$path" ]; then printf '%s\n' "$path" >>"$BACKUP/bootstrap.list"; fi
done
tar -C / -cpf "$BACKUP/bootstrap.tar" -T "$BACKUP/bootstrap.list"
for unit in lumenos-control-bootstrap.timer lumenos-control-bootstrap.service; do
  if systemctl cat "$unit" >/dev/null 2>&1; then systemctl stop "$unit"; fi
done
systemctl stop lumenos-control.timer lumenos-control.service lumenos-control-auth.socket
systemctl stop 'lumenos-control-auth@*.service'
if systemctl cat lumenos-control-networks.socket >/dev/null 2>&1; then
  systemctl stop lumenos-control-networks.socket 'lumenos-control-networks@*.service'
fi
systemctl stop lumenos-web.service
tar -C / -cpf "$BACKUP/payload.tar" \
  etc/pam.d/lumenos-control \
  etc/systemd/system/lumenos-control-auth.socket \
  etc/systemd/system/lumenos-control-auth@.service \
  etc/systemd/system/lumenos-control.service \
  etc/systemd/system/lumenos-control.timer \
  usr/lib/sysusers.d/lumenos-control.conf \
  usr/local/lib/lumenos-control usr/local/libexec/lumenos-control-pam \
  usr/share/lumenos/control-component.json \
  usr/local/sbin/lumenos-web usr/share/lumenos/web-component.json
cp -a /etc/lumenos/control.json "$BACKUP/control.json"
# Stop if any backup command fails. Never extract over an incomplete backup.
tar --no-same-owner --no-overwrite-dir -C / -xpf "$ARCHIVE"
install -o root -g root -m 0755 "$BRIDGE" /usr/local/sbin/lumenos-web
systemd-sysusers
systemctl daemon-reload
systemctl enable --now lumenos-control-auth.socket lumenos-control-networks.socket lumenos-control.timer lumenos-control-bootstrap.timer
systemctl start lumenos-web.service lumenos-control.service
```

Use a fresh BACKUP directory, retain it until health and real PAM tests pass, and
stop on any command failure. The archive contains root-owned payloads, never TLS
keys, account passwords, config or the grants database. This coordinated upgrade
includes the separately reviewed web bridge, so restart lumenos-web for the code
change. Group membership alone needs no restart if it is unchanged. The backup
includes the bridge and web receipt; rollback restores both with the control set.
For a dev hand-install, record the reviewed binary override with the backups;
do not misrepresent the old web receipt as a newly built component. Production
image builds must regenerate the web component through prepare-web-kiosk.py.
If qualification fails, restore the entire matched payload together:

```sh
for unit in lumenos-control-bootstrap.timer lumenos-control-bootstrap.service; do
  if systemctl cat "$unit" >/dev/null 2>&1; then systemctl stop "$unit"; fi
done
systemctl stop lumenos-control.timer lumenos-control.service lumenos-control-auth.socket
systemctl stop 'lumenos-control-auth@*.service'
if systemctl cat lumenos-control-networks.socket >/dev/null 2>&1; then
  systemctl stop lumenos-control-networks.socket 'lumenos-control-networks@*.service'
fi
systemctl stop lumenos-web.service
rm -rf /usr/local/lib/lumenos-control
rm -f /etc/systemd/system/lumenos-control-networks.socket \
  /etc/systemd/system/lumenos-control-networks@.service \
  /etc/systemd/system/sockets.target.wants/lumenos-control-networks.socket
rm -f /etc/systemd/system/lumenos-control-bootstrap.service \
  /etc/systemd/system/lumenos-control-bootstrap.timer \
  /etc/systemd/system/timers.target.wants/lumenos-control-bootstrap.timer
tar --no-overwrite-dir -C / -xpf "$BACKUP/payload.tar"
tar --no-overwrite-dir -C / -xpf "$BACKUP/bootstrap.tar"
cp -a "$BACKUP/control.json" /etc/lumenos/control.json
systemctl daemon-reload
systemctl start lumenos-web.service lumenos-control-auth.socket lumenos-control.timer lumenos-control.service
if [ -L /etc/systemd/system/timers.target.wants/lumenos-control-bootstrap.timer ]; then
  systemctl start lumenos-control-bootstrap.timer
fi
```

The helper holds its lane lock across PAM. Anonymous checks therefore serialize;
a busy or slow PAM check can exhaust another first login's 10-second alarm and
return 503. The web password budget refunds helper unavailability, including
timeouts, but this does not guarantee login availability under sustained load.
Wrong passwords still consume the per-peer budget. A corrupt boot-local gate
fails closed until reboot; alarm-terminated helper instances may appear failed
in the journal.

Successful sign-in now evicts the least-recently-used owner session when the
16-session cap is full. Wrong password attempts cannot evict a session. Eviction
is audited before memory state changes; a failed audit cannot displace the old
session. Valid owner attempts skip the anonymous soft failure delay, while both
root lanes and per-peer owner budget remain enforced.


## Safe offline archive creation

Use scripts/package-control-overlay.py --root STAGED_OVERLAY --output NEW.tar.
It verifies the component, packages only children (no '.' or './' entry), fixes
archive directory modes at 0755 and refuses replacement of an existing archive.
Use --no-overwrite-dir on extraction and rollback even with reviewed archives.
Do not package an overlay with `tar -C STAGED_OVERLAY ... .`: the staging root's
mode must never become an archive entry for the installed filesystem root.

Idempotency receipts are in memory for 3600 seconds. The no-reclaim retry rule
applies during that window. After an hour (or service restart), a reused key can
be treated as a new request and reclaim foreground. Agents must retry promptly;
a delayed old answer needs a fresh owner request, not an indefinite replay.

## Registered background services

The owner site's **Services** view controls only root-registered units. Agent keys
cannot read or change these routes. Registry files live under
`/usr/share/lumenos/services/`, owned by root with no group/world write access,
including their ancestors. The helper reloads and validates the registry for each
request. There is no network registration, arbitrary-unit, command, path or journal
endpoint. Optional log viewing is deferred.

Built-ins and their actual `ConditionPathExists` gates:

| ID | Unit | Marker under `/etc/lumenos/sensors/` | Sensor |
|---|---|---|---|
| presence-cam ("Motion & presence") | lumenos-presence-cam.service | enable-presence-cam-prototype | camera |

`motion` (lumenos-motion.service, `/run/lumenos/motion.json`) was RETIRED on 2026-12-22: nothing on the display path read its output, and it duplicated presence-cam. It is no longer registered or shipped; privacy Block still stops `lumenos-motion.service` as a fixed legacy camera unit on upgraded Mirrors, and image derivation removes its files.

| dim | lumenos-dim.service | enable-dim-prototype | existing presence only |
| lightsensor | lumenos-lightsensor.service | enable-als-windows-prototype | camera |

The helper creates a missing sensors directory securely, never follows symlinks,
and accepts an existing empty, trusted regular marker (the units gate on existence).
New markers contain `enabled\n`. No marker is created by packaging/installing the
control component. Starting the control socket does not start a sensor.

**Automatic** enables the unit, creates its gate, and starts it now. **Manual**
disables boot startup, creates/preserves its gate, and preserves running state.
**Off** disables and stops the unit, confirms it stopped, then removes the gate.
**Stop** preserves the selected start mode; Automatic will still start at next boot.
Off is a stop/disable/gate policy, not a systemd mask: an administrator can override
it outside the API. Externally masked/missing units are unavailable here.

Camera/microphone Start, Restart, Manual and Automatic require password re-entry
using the current owner session. Stop and Off do not. Motion and presence-cam are
mutually exclusive: to switch, explicitly set the previous feeder Off. No camera
service is implicitly stopped or activated. Some services use `camhub` as a shared
dependency; stopping a feeder does not prove the camera or another sensor consumer
is off. The UI makes that limitation explicit. This control does not grant remote
camera frames, microphone data, or logs, and does not implement a new privacy LED.

The unprivileged server sends only a registry ID and a fixed operation to
`/run/lumenos-service-control.sock` (root:lumenos-control 0660). The socket-activated
root helper verifies `SO_PEERCRED`, resolves the root registry itself, and executes
`/usr/bin/systemctl` with fixed argv, no shell, no password prompt and bounded
subprocess deadlines. It has no network and no capabilities, a restricted syscall
set, a 50-second runtime cap and bounded instances. The server UID is the trusted
owner-consent adapter, just as for key management; compromising that UID defeats
web-session policy, but does not allow arbitrary units or arbitrary paths through
the helper. App sandbox UIDs must never join lumenos-control.

The helper serializes changes under a root-owned lock and enforces a shared
12-changes/minute boot-bound limit. Root intent and result records are fsynced to
`/var/lib/lumenos-service-control/audit.jsonl`; a crashed operation can leave an
intent without a result, which is an uncertain outcome. The web audit additionally
records a non-secret session digest reference, service ID and action, never a
password or cookie. Failed/partial changes are not rolled back blindly: status
reports actual active state, boot enablement and gate separately. Refresh before
retrying. A timed-out request may have reached systemd; an HTTP failure is not proof
that nothing happened.

Owner API: `GET /owner/services` uses a same-origin owner session;
`POST /owner/services/{id}` uses cookie + exact Origin + CSRF, and exactly either
`{"action":"start|stop|restart","password":"..."}` or
`{"mode":"automatic|manual|off","password":"..."}` (password optional for
unprotected changes). No agent scope grants access. The new files and generated
OpenAPI are included in the component receipt and checked by image admission.

A future root package installer may register `app-<id>` with the matching
`lumenos-app-<id>.service`, declared uses and no free-form marker paths. Its fixed
unit template must gate startup on the helper-controlled
`/etc/lumenos/sensors/enable-app-<id>` file. Package install/uninstall, permission
approval, egress sandboxing and app publication are separate work; the owner API
cannot create such a registration.

### Offline verification and later approved deployment

Run `python3 -m unittest discover -s tests -p 'test_control_service*.py'` and
`python3 tests/control-services-browser.py --out <review-directory>` from the repo.
The browser test uses a synthetic HTTPS server, fake credentials and fake systemd;
it never invokes a host service or sensor. The image tests use an existing reviewed
ARM64 PAM helper; the service helper is architecture-independent Python.

Follow the canonical verified overlay packer and the upgrade procedure above;
extract with `--no-overwrite-dir`. Include the new socket and instance unit,
registry files, Python modules, site files and receipt together, then daemon-reload.
Image installs include the new socket activation link. A manually approved upgrade
must enable/start `lumenos-service-control.socket` along with the existing control
socket/timer before restarting control. Do not start a camera feeder as a deployment
smoke test. Verify the passive status view first; camera activation requires Riley's
separate OK and password confirmation.

Before rollback, record current status, set any services enabled during testing to
Off through this helper, and verify stopped/disabled/gates removed. If that fails,
resolve it explicitly with the owner before removing the helper. Stop/disable the
new socket and instances before restoring an older component. Restoring old files
alone does not undo systemd enablement or camera activation. Preserve the root audit.

The server binds each change to the SHA-256 of the exact registry entry it checked
before requesting password confirmation. The root helper compares that value to
its independently loaded entry before any change; a concurrent package/registry
update yields `service_registry_changed`, requiring refresh and fresh confirmation.
The digest is a continuity check, not an alternate source of policy authority.

## App full-screen video (the browser stage)

- An app video plays full screen in the kiosk page, muted, normally under the platform's "app is playing"
  card. The sound is the video's companion sound (manifest `sound`), started as an ordinary app
  audio run through lumenos-media. Native playback and camera access remain separate.
- The only start is the owner action route (`POST /owner/apps/{app}/actions`, `media.play
  {media, surface: "stage"}`): app installed from the signed store, `display:stage` approved.
- `apps_stage.py` holds the one live run on the control object: the clip and poster bytes, read
  through the digest-checked media path before the card is shown. They are dropped when the card
  clears, on Stop, when custody ends and on any failure.
- The kiosk `/display` reply carries `stage`: `{publisher, id, revision, seconds}` (the card's
  identity) or `null`. An owner-granted `stage-without-card` adds `without_card: true`
  for that exact run. The renderer can omit the label but must still paint the picture.
  Only standalone audio with `sound-without-card` skips card publication and receipts.
  Both exceptions require an awake, non-quiet display and a live owner session throughout.
- Kiosk socket, peer uid checked: `GET /stage/clip` (`video/mp4`) and `GET /stage/poster`
  (`image/webp` or `image/jpeg`). No id, path or query. 200 with the exact admitted bytes only
  while that run's card is on the display with the stored revision; 404 otherwise; 400 for a query.
- lumenos-web proxies them as `GET /api/stage/clip` and `/api/stage/poster`: Host check, query
  refused, 8 MiB cap, fixed content types, single byte ranges, 404 when no run is live, 503 when
  the control core cannot be read.
- The receipt for a stage card must say the full-screen layer is painted: `card.stage: true` in
  `POST /ack` (one optional boolean in the card object, advertised in the feed as `ack.stage`;
  ignored for ordinary cards; non-boolean is `400 ack_invalid`). A page without the stage layer
  never sends it, so the wait (6 s) ends in `app_card_not_visible` and nothing starts.
- A receipt that arrives after Stop, or after another card retired this one, starts nothing: the
  card revision (and for the stage, the held run) is checked again right before the commit.
- Nothing starts sound until the page has painted and sent the card receipt. Losing the receipt,
  the display or the owner session stops the sound within the custody poll and clears the stage.

## Voice ("Hey Lumen") and the wake-word indicator

- `indicator.py`: the wake-word adapter on `/run/lumenos-indicator/wakeword.sock` (peer uid
  `lumenos-wakeword`, protocol in `services/lumenos-wakeword/INDICATOR-PROTOCOL.md`) and the
  state the renderer draws. The kiosk `/display` reply carries `indicator` and `voice`; the
  light `GET /indicator` carries only those two; the renderer ACKs, per surface, what is on
  glass with `POST /ack {indicator_seq, voice_seq, indicator, voice}` (each `shown|cleared|hidden`;
  kiosk peer only; proxied by lumenos-web as `/api/display/indicator` and `/api/display/ack`).
  Leases (both kinds), renewals and every positive voice reply need a trusted, fresh, known-awake
  display (`/run/lumenos/ui/state.json` from lumenos-ui-state with the shared lumenos-dim policy;
  missing/stale/untrusted = not awake) AND a ≤2 s ACK showing the current sequences. Grants are
  4 s; a 0.25 s sweep revokes every lease when the display is not awake, the renderer reports the
  glyph hidden, or it stops confirming it for 2 s (glyph held through the client's 3.5 s capture
  stop grace). Voice requests are ordered: only a wake admits a new request; late states of
  older requests are `stale_request`. Details: INDICATOR-PROTOCOL.md "Control side" and
  mirror-notes/voice-first-class-contract.md section 7.
- `voice_routes.py` (`GET /owner/voice`, `POST /owner/voice/enable` with password,
  `POST /owner/voice/disable`), `voice_policy.py` and the root `voice-helper.py`
  (`lumenos-control-voice.socket`, Accept=yes). The helper writes `/etc/lumenos/wakeword.json`
  only after the installed daemon validator (`/opt/lumenos/wakeword/lumenos_wakeword/config.py`)
  accepts it, the token to `/etc/credstore/lumenos-wakeword.bridge-token` (0600, never read
  back), and `lumenos-wakeword.service.d/50-network.conf` (`IPAddressAllow=` the bridge IP), then
  `daemon-reload`. On/off uses the existing service-control helper for the registered
  `wakeword` service (mode automatic / restart / off); nothing about its generic policy changed.
- Not hardware-qualified: tmpfiles group ownership, ImportCredential from credstore, and the
  renderer side of the ACK need a target run.

## Owner Updates view

`GET /owner/updates` is passive: owner session and same-origin rules, no network
check or install, `Cache-Control: no-store`. It reports, per component (UI and OS), the
installed and available versions, last check, the queued/running/outcome job, and the
updater's own public status document (`lumenos-update status --json`,
`lumenos-os-update status --json`): phase, download bytes, signed release notes and the
`components` from → to list. Root re-validates every document (known phases and results,
plain bounded text; see `updates_policy.document`) and adds `this_boot` (its `boot_id` is
this boot's kernel boot id; never inferred from wall time, which steps), `stale` (an
in-progress phase no updater is working on) and `operation`.

**Each document is bound to the latest job.** The worker hands the updater its job id
(`LUMENOS_UPDATE_OP_ID`, set only by root in `Backend.execute`), and every status write
stamps `op_id`, `boot_id` and `monotonic_ms` (CLOCK_MONOTONIC). Root shows a document
against the component's latest job only if it is the job's own (`operation: job`) or
provably later (`operation: other`: same boot and a later monotonic stamp, or this boot
when the job was in an earlier one, e.g. boot-ok's commit after an OS install). Anything
else (the previous run's commit while a new install is queued, or a run whose status write
failed) is withheld: `progress: null`, `progress_withheld: true`, and the OS state comes
from the job (`result-unconfirmed`, `failed`, `busy-refused`, `interrupted`), so an
earlier operation's result is never shown as this one's. The writer stamps stay root-side.
An unreadable document is reported as `progress: null` / `status-unavailable`, never as
success. Notes are rendered as text, never HTML. Apps is reserved as an empty list.

`POST /owner/updates/check-now` and `/owner/updates/os/check-now` take `{}`;
`/owner/updates/install-now` and `/owner/updates/os/install-now` take `{"password"}` (the
site's password dialog; 401 `update_password_required` / `login_failed`). All need owner
cookie, exact Origin and CSRF; agent keys cannot invoke them. They return **202 Queued**,
not completion. The browser polls every 2 s while a job runs or a phase is moving, and
every 5 s while the Mirror restarts for an OS install (the owner session ends with the
restart; sign in again to see trial → committed or rolled back). Install now bypasses
`INSTALL_HOURS` but retains signatures, platform/layout admission, the exclusive lock,
no-downgrade, the health check and rollback. No unit, path, component, channel, URL,
command, version override or rollback argument can be supplied. One job runs at a time
across UI and OS, and none starts while either updater's lock or the shared mutation lock
is held (read from `/proc/locks`, never probed by taking it: winning that race would make
boot-ok wait or a timer run refuse).

**One mutation lock serializes every update.** That dispatch snapshot is advisory: the
real serialization is `/run/lumenos-update/mutation.lock`, which `lumenos-update` and
`lumenos-os-update` both take (non-blocking) before their own lock for every check, apply,
rollback and boot-ok, whether a timer or an owner job started them. So the automatic UI
and OS timers and owner jobs can never mutate at once. A held lock exits 75 and changes
nothing; the job ends `busy-refused`. boot-ok instead waits up to 15 min for it (a UI apply
is bounded at 14) and its unit retries on 75, so a trial is never left unjudged. Every unit
that runs a mutation keeps the tmpfs dir (`RuntimeDirectory=lumenos-update`, preserved).

**OS admission (`os.admitted`) is decided by root for this boot**, from on-device facts
only, never from source or QEMU tests:

1. `/usr/share/lumenos/layout` reads `ab-1` (written into the slot image by
   `image/ab/build-slot.py`). Absent: `layout: single-root`, `reason: single_root`; the page
   says OS updates are not available on this install layout (not an error).
2. The kernel command line names exactly one `lumenos.slot=a|b`.
3. `lumenos-os-update`, `lumenos-abctl` and `lumenos-update` match the pins in
   `updates-backend.json` (`os.updater`, `os.abctl`, top level).
4. `/lumenos/userdata` is a mount point.
5. boot-ok's receipt `/run/lumenos-os-update/layout.json` (tmpfs, root, 0644) names this
   boot id, the booted slot as `active` and no `trial`. boot-ok writes it after its
   verdict, from the control block it re-read, so during a trial's health wait the reason
   is `boot_check_pending`.

`/owner/updates/os/*` refuse with 409 `update_layout_not_admitted` otherwise; the worker
re-checks before running `lumenos-os-update apply --now`.

Admission is layout linkage for this boot (the running slot is active, no trial pending).
It is **not hardware qualification**: it does not show that U-Boot's trial-boot writes and
automatic rollback passed hardware tests. `os.hardware_qualified` is `false` until a
reviewed root-side qualification fact exists, and the page and install dialog say so
wherever an OS install is offered.

A separate peer-UID-checked Unix root adapter queues only the four fixed image-owned
units, `lumenos-control-ui-check.service`, `lumenos-control-ui-install.service`,
`lumenos-control-os-check.service` and `lumenos-control-os-install.service` (the OS
two carry `ConditionPathExists=/usr/share/lumenos/layout`; os-install has device access
for the control block and runs for up to 2 h). They run the pinned updaters through
`update-worker.py` under bounded runtime, memory and task limits. The controller cannot stop/control the OS or arbitrary
system units. The root adapter itself has no network; the two download jobs have
only the networking needed by the existing signed updater. The updater
and shared mutation locks arbitrate with the automatic timers. Queued/running jobs and outcomes
are durable under `/var/lib/lumenos-control-updates`; boot identity and monotonic
time detect an interrupted job without wall-clock/NTP extensions. A killed updater
may leave its own pending activation; Install now offers Finish recovery in that
case and invokes the existing recovery path.

`updates-backend.json` binds the exact expected updater script hash/length into the
control component. The root adapter checks trusted ownership/path and that pin,
then passes a held script inode to `/usr/bin/python3 -I` rather than reopening its
pathname. A partial control-only upgrade over an older updater fails closed. The
new updater check command persists signed availability/last-check under its lock;
version ordering compares numeric prerelease identifiers numerically, so
`dev.10` cannot be replaced by `dev.2`.

**Package ownership:** the updater remains owned by the web component, not duplicated
inside the control archive. A fresh image must stage both from the same reviewed
source. A manual upgrade must install the matching updater and update/revalidate
its web-component receipt along with the control archive; preserve configured
channel/timezone and other per-unit settings. A control-only archive is not a
complete Updates deployment. No install/swap was performed by these build tools.
Enable/start the new passive `lumenos-control-updates.socket` for an approved manual
upgrade; do not start the check/install worker units as a deployment smoke test.
Back up receipts/files and wait for both background and timer updates to be idle
before replacing or rolling back either component.

`lumenos-os-update` loads `lumenos-update` and `lumenos-abctl` by path; the adapter passes
their held, pinned fds as `LUMENOS_UPDATE_LIB` / `LUMENOS_ABCTL_LIB` (`/proc/self/fd/N`)
and no other variable, so no device, userdata or channel override reaches it.

Offline checks: `tests/test_control_updates.py`, `test_control_update_routes.py`,
`test_lumenos_update.py`, `test_lumenos_os_update.py` (layout receipt), and `control-updates-browser.py --out <review-directory>`.
Tests use injected systemd/credentials/downloads, real local TLS/Unix plumbing and
locally signed synthetic update fixtures. The real root sandbox, network access,
restart/rollback behavior and automatic timer race still need approved on-device
qualification before claiming hardware readiness.

### Optional wake-word service registration

The Services helper recognizes an optional root-installed `wakeword` entry only
with unit `lumenos-wakeword.service`, uses `[microphone,network]` and the fixed gate
`/etc/lumenos/sensors/enable-wakeword`. The wake-word component owns that registry
file and unit; control does not install a model, config, registry entry or microphone
activation by itself. A missing/untrusted `/etc/lumenos/wakeword.json` refuses
Start/Restart/Manual/Automatic before enablement or gate creation. This checks the
configuration's presence/trusted regular-file geometry, not its model/bridge validity;
the wake-word unit's own preflight remains responsible for semantic validation.
Stop and Off still work if configuration is removed. Owner password re-entry is
required for microphone activation, as for camera services. This integration is
not approval of unattended wake-word capture or collection: protected indicator,
spool safety and target qualification are reviewed separately.

### Camera and microphone masters

The owner-only Camera & microphone view controls a persistent root permission for
registered consumers, separately from their Automatic/Manual/Off service mode.
Allow requires the current Mirror password and starts nothing. Block needs the
owner session, exact Origin and CSRF, but no password re-entry. It first removes
and fsyncs the native allow gate, then disables/stops every registered consumer
and the fixed camera hub (or microphone-test job). If a stop cannot be confirmed,
it reports an incomplete stop and keeps the deny policy; refresh and retry Off.
Block is not held behind the enabling rate budget. If audit storage fails, root
still attempts deny and every stop, but returns an unconfirmed result.
Do not interpret the switch or the active-service list as a verified physical
hardware mute or camera LED measurement. Other local processes are not measured.

Control owns `/usr/share/lumenos/services/wakeword.json` so wakeword is listed even
when its optional daemon/config/models are absent. The wakeword package must not
also claim that installed path in its receipt. Missing local setup refuses On.
The fixed built-in sensor units and camera hub receive native systemd allow-gate
conditions. A future app installer must put the corresponding conditions in its
fixed unit template for every declared sensor; this does not install apps.

Fresh images have no `/etc/lumenos/privacy/{camera,microphone}-allowed` files, so
starts are blocked. These root-owned atomic files are the authority, not a second
JSON copy. Existing running services are not stopped by staging/installing the
component: after an upgrade, check the view and explicitly Block if needed. A
blocked-but-active/unknown consumer is shown as unconfirmed, not as stopped.

The gain route probes only the fixed ALSA `Mic Capture Volume` control and exposes
0–100 percent when available; no client can choose a device or command. The
five-second microphone level test is explicitly **unavailable in this build**:
it needs the separately reviewed protected platform indicator and bounded capture
shutdown integration. No test recording is opened or saved through this route.
There is no camera preview endpoint or raw audio endpoint. Agent keys cannot
access any owner privacy route. The draft meter worker is not packaged.

Upgrade the matched control files, native units/conditions, registry and receipt,
run `systemctl daemon-reload`, and activate the privacy socket with the other
control sockets before restarting the web service. Use the reviewed overlay
packer and `tar --no-overwrite-dir`; keep the prior matched set for rollback.
Never bypass a missing or unconfirmed protected indicator with an ordinary toast.


Review follow-up: legacy `camhttp@*.service` is not an owner camera-preview API.
Its template receives the master condition plus `ConditionPathExists=!/`, an
always-false native condition, so allowing the Camera master cannot expose its
unauthenticated LAN stream. Block discovers loaded and installed instances via
fixed systemctl queries and stops/disables them, including already-running ones;
8080/8081 are also checked explicitly. Discovery failure reports unknown/incomplete
and still attempts the known stops. This is distinct from the future authenticated
camera-preview design. Do not remove this guard merely to enable a motion feeder.

Block first attempts durable deny before validating the control lock, then repeats
it under the shared lock to serialize against an in-flight Allow. A corrupt lock
still makes stops unconfirmed; it does not leave a valid allow gate merely because
an unrelated lock file has a stray hard link. An already-open owner session can
Block with cookie+Origin+CSRF while PAM is unavailable; Allow still requires the
live password checks. The UI renders the authenticated Block response directly,
so a follow-up PAM outage cannot leave the old Allowed state labelled confirmed.

Owner UI installation uses UMask=0022; stage_release also explicitly publishes
UI directories0755 and all payload/manifest files0644, independent of caller
umask. Private updater/job state remains in its0700 state directories. The root
updater script changed again: rebuild its pin and web receipt with the matched
control component; the older paired script must not be reused with this update.


## Fresh-install owner endpoint bootstrap

Two independent timers avoid holding the boot transaction. `lumenos-control.timer`
requests the configured service once after boot, independently of discovery or
certificate-SAN checks. `lumenos-control-bootstrap.timer` attempts provisioning
after about 15–75 seconds and retries while prerequisites are missing. It stops
for the rest of the boot after success; a later operator Stop stays stopped. It creates the
endpoint only after `/var/lib/mirror-firstboot/critical.done`, a synchronized
clock and exactly one private primary IPv4 address are available. No camera,
microphone or PAM operation is performed by this bootstrap. The configured
Mirror password remains the PAM/SSH account password set by firstboot.

A new per-unit certificate/key is generated once in the private bootstrap state
and reused. Config is root-owned `/etc/lumenos/control.json`; it is never replaced
by an ordinary boot. `/etc/lumenos/control-info.json` contains only the HTTPS URL,
certificate SHA-256 and fixed-address policy, so the installer can retrieve it
through its authenticated first-boot SSH channel. The fingerprint must still be
checked over that channel; finding this public file over the LAN is not trust.
For a new endpoint the bootstrap requests the unprivileged web service after
validation. Existing operator configuration is preserved and may start even if
the optional discovery/SAN check cannot be completed. Unchanged discovery data
is never rewritten. Missing firstboot, clock or LAN readiness is a normal wait,
not a failed systemd unit. Public runtime status (state, reason, timestamp, no
secrets) is written to `/run/lumenos-control-bootstrap/status.json`; this is a
consumer hook, not yet an on-glass settings-status widget.

Recovery reclaims a partially service-owned TLS staging directory using CAP_CHOWN
before deleting its contents. An unpublished certificate for an old IP may be
replaced before control.json exists; published identity is never silently rotated.
If the firstboot hostname cannot be represented safely in a DNS SAN, the new
IP-pinned endpoint uses the additional name `lumenos-mirror` instead.

This version retains explicit-IP binding and exact Host/Origin checks. Reserve
the initial address in DHCP. An address change requires explicit administrator
configuration/certificate-pin migration; the bootstrap does not silently widen
the bind or rotate the owner identity. IPv6-only or ambiguous multi-address
networks remain unconfigured and retry; existing operator config is preserved.
At boot, status also records whether the configured IPv4 address is still assigned.
A missing address reports the DHCP/pin-migration recovery action without rebinding.
This is a boot check, not continuous DHCP monitoring.
No owner credentials, config or TLS identity are baked into a generic image.


Bootstrap failure recovery: a provisioning failure replaces the public runtime
status with `state:failed`, a bounded exception category and the current attempt
count. Expensive attempts are counted before work starts, so a timeout/crash also
consumes the per-boot budget. After five attempts it stops retrying for this boot;
ordinary missing-network/clock/firstboot waits consume none. This is reported in
the status file rather than leaving a failed unit retrying forever. An existing
configured service is started only by its own boot timer, never by discovery.

After inspecting/fixing the root cause, a root operator can clear only the runtime
budget and retry without deleting configuration, TLS or pins:

```sh
sudo systemctl stop lumenos-control-bootstrap.timer lumenos-control-bootstrap.service
sudo rm -f /run/lumenos-control-bootstrap/done /run/lumenos-control-bootstrap/attempts.json
sudo systemctl start lumenos-control-bootstrap.timer
```

The optional TLS DNS name is checked label by label (1–63 alphanumeric/hyphen
characters, no leading/trailing hyphen), with a 64-character total CN bound.
Anything unsuitable falls back to `lumenos-mirror`; the explicit IP origin and
certificate IP SAN remain unchanged.

### New-owner setup guidance

The peer-checked Unix `/display` feed (proxied as `/api/display`) includes `setup`:

```json
{"schema":1,"base_url":"https://192.168.1.196:8443","certificate_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","owner_signed_in":false,"show_setup":true,"status":"ready","ts":2000000000.0}
```

The address above is an example, never a renderer default. The running control daemon supplies its admitted HTTPS origin, actual bind address and loaded certificate fingerprint. It advertises them only after its HTTPS listener starts and while that address is assigned locally. An unassigned address gives `status:"address_changed"`; missing/unsupported configuration, an address-inspection failure or a stopped listener gives `status:"unavailable"`. Both suppress `base_url` and `certificate_sha256` to null. This is local address admission, not a LAN reachability or browser-trust test. The fingerprint is public; show the complete value for certificate comparison, not a prefix described as full verification.

This does not implement DHCP migration. `control.json` and `control-info.json` retain the fixed-IP contract: reserve the address in DHCP. Changing it needs an administrator to update the explicit bind/origin, certificate and network allowlist together and restart control. There is no DNS lookup, remote fetch, automatic rebind or certificate rotation in setup guidance. IPv4 secondary-only addresses may safely suppress guidance because the unprivileged ioctl reads primary addresses; IPv6 uses the kernel's address table. The reader needs no NETLINK socket or new sandbox permission.

The face displays “Set up this mirror” in Main only when `show_setup && status === "ready" && base_url` and no agent foreground occupies Main. It yields to foreground and protected overlays, respects screen sleep, and never enters, retires or evicts agent messages. Discard a previous address when the object is missing/unavailable or the feed is stale; do not continue showing a cached IP. Existing UI releases can ignore this additive object.

The first successful `/owner/login` atomically marks `owner_signed_in:true` and `show_setup:false` in SQLite with its login audit. Failed logins, SSH, agent requests and password re-entry do not count. On upgrade, existing `owner.login` audit evidence initializes the preference to hidden. A later explicit “Show setup address on the Mirror” choice survives subsequent logins and restarts. The flag means “has signed in at least once”, not a current session or completion of every setup task.

Owner UI integration uses `GET /owner/setup` (owner cookie and the existing same-origin read rules, no-store), which returns the feed object plus an independent integer `revision`. `PUT /owner/setup` takes exactly `{"revision":1,"show_setup":true}` with owner cookie, exact Origin and CSRF. It needs no password re-entry. A stale revision returns `409 setup_revision_changed`; invalid fields return `400 setup_fields`. Refresh before retrying a conflict. Changes are atomically audited as `owner.setup`; disk/audit failure preserves the previous choice. Face/settings revisions and agent grants do not change. This API never accepts an address, certificate, HTML or agent content.

### Face schedule and backlight

Stored face `rules.sleep` is the one source of the face Sleep time window. The control daemon runs `face.py active_page` with the Mirror clock/timezone and trusted root-owned scalar presence/heartbeat inputs, independently of kiosk requests. Every second it atomically publishes `/run/lumenos-control/face-sleep.json` (0644 inside the systemd-owned control runtime directory); there is no eMMC fsync loop. The same successful publication appears as `face_sleep` in `/display`. Before a successful publication, on an error or after its lifetime it is null. Preview documents never change this power schedule.

The exact schema is `FaceSleep` in OpenAPI and `face_sleep.py SCHEMA`. Shared bytes and refusal vectors live in `tests/fixtures/face-sleep/` with a SHA manifest:

```json
{"schema":1,"boot_id":"11111111-2222-4333-8444-555555555555","generation":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","seq":1,"mono_ms":100000,"valid_for_ms":3000,"active":true,"asleep":true,"page":"home","why":"sleep","wake":"none","mode":"off"}
```

`mono_ms` uses the kernel monotonic clock, not browser performance time or wall time. `seq` advances on each publication; `generation` is the control process's random generation. `boot_id` must match this kernel boot. A file consumer must use a held no-follow ancestor walk, bounded regular single-link file <=4096 bytes, root/control ownership with no group/other writable ancestors, strict types/keys and the consistency rules in the schema. Accept only age 0..3000 ms. A repeated generation/seq never refreshes a deadline; backwards seq or a changed body at the same seq is invalid. A new generation may restart seq; reject already retired generations. Missing, stale or invalid data means `mode:pass`: run the EXISTING dim policy, which may itself be full, quiet or off. It does not mean always brighten or stay indefinitely dark.

`active` means a valid clock and currently inside the enabled stored Sleep time window, using the existing day-of-start, timezone/DST and end-exclusive rules. In an active window, `mode:off` means brightness 0 plus bl_power 4. With wakeOnMotion enabled, a live motion hold gives `mode:full` (existing FULL_PCT), returning to off when the hold ends. The pure resolver's `why` can still be home/window during a motion wake when no motion page is selected; `wake:motion` disambiguates it. Outside the window or without a credible clock, mode is pass. During an active face window this decision wins over legacy quietHours/nightClock/manual-wake/dark/idle; outside it those policies remain unchanged. Do not copy the face rule to quietHours.

The dimmer and `lumenos-ui-state` call the same read-only `display_state` intent consumer with **POLICY_API 2**. The UI record carries `policy_api:2`, kernel `boot_id`, `mono_ms`, and `faceSleep:{mode,status,why,frame,observed_ms}`; a fresh `frame` is the exact validated producer object above. `mono_ms` copies the actual face-file observation time (`observed_ms`), after policy IO, not a newly minted publication stamp. The UI still fails visually awake when the module or feed is missing/unreadable, but that availability fallback never qualifies microphone consent. Control requires two separate freshness checks in the same kernel boot: **consumer now minus UI observation 0..5000 ms**, and **UI observation minus source frame 0..3000 ms**. Direct root reads still require source age 0..3000 ms at their actual read time. Copied frames must not be judged against the final reader's now: the producer's 1-second cadence plus UI's 2-second sleep and compute time would otherwise cause spurious dropouts. Re-reading a file cannot change either deadline. Control also requires matching face mode/why and shared-policy full/quiet intent. An API1/cached pre-face module, stale/invalid/missing face input, Off, or unknown boot pauses voice. Existing wall freshness, writer liveness and renderer ACK gates still apply.

Root applies `backlight_state`, a separate application guard, before both startup and every poll. A fresh face Off intent waits for a trusted API2 UI record that also observes Off, asleep, in the same producer generation, with no future source seq/time. A previous seq is accepted only if it was fresh at UI observation and that observation is within its separate five-second deadline. Such evidence must remain continuously valid for **9 seconds** before brightness 0/bl_power 4, allowing the awake cache, adapter sweep, an outstanding 4-second lease (even with a stalled renewal), and bounded capture-stop grace to finish while the panel remains lit. A lost/mismatched record immediately returns full and resets the wait; there is no indefinite stale-Off hold. This is an Off-readiness acknowledgement, not UI permission to turn off an otherwise awake policy; it cannot activate a window or extend a motion hold. Root never follows a UI-only Off. The legacy policy outside a fresh face Off remains unchanged.

The renderer uses the fresh resolved asleep/page result (except its local preview page); expiry returns to normal local rules. Backlight mode remains policy INTENT, never a hardware write receipt. The power unit must actually be enabled/running before the owner checkbox can promise physical sleep; publisher tests alone do not prove it. Enabling that service is a separate explicit owner action, not a side effect of writing this file.

Deliver the dim consumer, control guard and matching released `lib/lumenos-ui-state.py` together through generated component receipts, preserving owner settings and all gates/service choices. Install the control guard before starting a newly face-aware dimmer; restart `lumenos-ui-state` to replace its cached module and refresh its effective groups, and confirm that process can actually read the feed. An old UI safely leaves schedule-Off waiting and voice paused. This source checkout's UI copy must be included in the separate UI release; updating only files on disk without restarting the cached process is insufficient. Hardware acceptance, not these records, must establish actual panel power and capture behavior.

Presence reads only `/run/lumenos/presence` and `/run/lumenos/presence-health` from root-owned non-writable paths. Unknown/stale/invalid input never creates or refreshes a hold. A distinct epoch activity event is anchored to monotonic time once: polling and wall-clock steps do not extend it. Rule edits recompute the hold. This installed provisional activity source also seeds at startup and counts ambient transitions; it is not proof a person is present. No camera opens, raw frames, diagnostic score-file authority or new permission is introduced here.

Agent cards/toasts, setup guidance and voice do not acquire wake authority through this feed. They cannot change the sleep mode or extend a motion hold. Whether agents should be allowed to wake a sleeping screen is a separate owner-policy decision. OS-side delivery of the dim/shared-policy consumer and a renderer supporting this field are required; an ordinary UI OTA alone cannot install it. Hardware acceptance must confirm brightness and bl_power, motion hold expiry, stale/control-death fallback, legacy-policy precedence and voice refusal while actually asleep, with the owner authorizing any camera or device action.


### Live owner status and the idle timer

Visible owner status views refresh every five seconds (Motion every two seconds).
Automatic reads send `X-Lumenos-Passive: 1`: they authenticate normally, but do not
extend the owner's idle session. Hidden views cancel passive requests. Mutations
invalidate visible status; passive replies never replace form drafts. A failed read
leaves state unconfirmed and controls locked until a successful read.

The service helper's fixed `snapshot` operation batches read-only systemd properties
for the registered units, with exact unit/alias identity checks. Privacy and Updates
also batch their unit reads; no start/stop result is cached.

`GET /owner/display` reports the root settings file's idle timer and the dim service
state, separately from `requested_idle` in the owner settings revision. A running
service is not proof of a hardware backlight write. `PUT /owner/settings` persists
that revision, then uses fixed helper operations `display-settings` and `set-idle`
(`seconds`, `expected` token) to update only `idleSleepSec` in
`/etc/lumenos/settings.json`. The write preserves other policy, uses the shared root
lock and a canonical-document CAS token, audits before writing, and atomically
publishes a root-owned 0644 file. Untrusted paths or private/malformed files are
refused. No service is started and camera/microphone access is unchanged.

The response includes `idle_apply.state: applied|unconfirmed`. Text/units/settings
may have committed even if the root write failed; the site explicitly reports that
partial result and allows a later Save to retry. Applied means the root settings
write was confirmed, not that the dimmer consumed it or the backlight changed.
The dim service and fresh presence evidence remain prerequisites.


### Failed wake-word start

Wake-word enable/restart failure is cleaned up inside the same root service lock:
remove its activation gate, disable boot, then stop. These cleanup attempts use no
second rate budget and preserve the voice settings/token. A failed disable does
not skip Stop. `service_enable_failed_off` means all three effects and the final
unit state were confirmed; `service_enable_cleanup_unconfirmed` makes no Off claim.
A killed helper or system failure can still interrupt cleanup; status remains
observable and Off/Stop stays available to the owner.

Voice reports systemd `auto-restart`, a failed Result, or an active unit with an
Off gate as error. A confirmed Off/inactive-or-failed unit stays Off, retaining
last-start diagnostics instead of offering a nonexistent Stop action. Negative
evidence from the exact fixed wake-word ExecStartPre `--check` accepts systemd's
numeric and signal forms (`status=4/ILL`, `status=9/KILL`). Runtime/signal failure
refuses enable/start/restart in both Voice and generic Services. Exit2 means invalid
configuration: corrected validated settings may be saved and checked by a new
start, rather than being locked out as a software failure. The site shows runtime
failure once, with Updates/administrator guidance; it has no runtime repair or
re-check control. This is
not a positive runtime qualification: a new runtime needs its own target check,
and replacing software does not turn an old failure into a pass. No model import,
mic capture or runtime check is run by a status read.

Background Services, Display, Motion, Privacy and Voice reads share a per-control
two-read budget, leaving helper capacity for owner mutations. Concurrent identical
reads coalesce; passive reads may reuse a completed sample for three seconds.
Updates reads use the same budget and coalescing without completed-cache reuse.
Presence is sampled afresh on every response. `service_observed_mono_ms` labels the cached status separately from the
response's `observed_mono_ms`. Manual reads bypass completed cache entries, and
service, privacy, voice and update mutations invalidate them before and after the
root call. Mutations bypass the background read budget and completed cache. The
cache never authorizes mutations: root privacy/flock/registry checks stay fresh. The browser
retains its two-second evidence poll so the five-second sensor deadline does not
produce routine false stale claims. Hidden views stop polling.


### Power prerequisites and paused voice

Owner state/display reads expose shared root presence evidence and `display_awake`,
the exact known-awake predicate used for microphone consent. False means asleep OR
untrusted/stale/unknown; it is not a physical-panel readback. Voice reports `paused`
with a reason while the running service cannot listen for that reason, and passive
refreshes can move it to armed without a manual Refresh. A running Manual service
has a Stop path; saving its settings restarts it and retains Manual startup mode.

Display/Schedules report the live dim unit and presence prerequisites. Sleep time
never silently enables a service: the owner may explicitly choose Turn on backlight
control through the existing fixed dim helper. Its actual result is checked. Missing
fresh presence warns about the idle policy's fail-bright fallback; camera-blocked
links to Privacy. No prompt starts a camera or alters the privacy master. The separate
face-sleep dim consumer remains an OS delivery prerequisite for schedule power-off.


The shared owner API client bounds all requests to 60 seconds and forwards caller cancellation (visible
status hooks retain their shorter abort/generation limits).
Timeouts and malformed/network replies are unconfirmed, never retried automatically:
a mutation may already have reached the helper. Unknown server codes remain available
as machine codes for typed handling but are not displayed raw to the owner. The power
browser regression stalls a mutation, advances its timer, verifies the uncertainty
message and no replay, then checks explicit recovery and a separate unknown-code reply.
CSRF recovery and remaining P2/P3 usability work remain separate follow-ups.
