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
native playback capabilities are false in this checkpoint. The display client
must report unavailable media rather than claim it played. UI owner settings are
persisted and published to the kiosk; units are applied there. The idle timeout is
only a requested setting: physical backlight/dim integration is not implemented.
The page labels it accordingly. Updates/apps are visibly unavailable.

## Packaging / provisioning (image owner, after review)

1. Build `pam-helper.c` for ARM64 against the image's PAM SDK, e.g. the appropriate
   cross C compiler with `-Wall -Wextra -Werror -O2 ... -lpam`.
2. Run `stage-control.py --output NEW_DIR --pam-helper ARM64_BINARY`. This creates
   an offline overlay + hash receipt, no enabling symlinks or per-unit secrets.
   Add Debian `python3-aiohttp` and `libpam0g` to the image contract; test build used
   aiohttp 3.13.2. Run systemd-sysusers so `lumenos-control` exists; `mirror` remains
   the existing non-root owner account.
3. After trusted time is established, run `provision-tls.py --output NEW_DIR
   --hostname mirror.local --ip LAN_IP`. It refuses replacement and a 1970 clock,
   creates a unique key/cert, and prints its SHA-256 fingerprint. Install private
   key mode 0600, owned by the service, inside a private trusted directory.
   Do not regenerate on ordinary boots. Installer must deliver the fingerprint
   through its authenticated first-boot channel; a QR code is not browser trust.
4. Adapt `control.example.json` to the actual interface/address and subnet. Install
   root-owned, non-writable `/etc/lumenos/control.json`. HTTPS only, fixed Host and
   Origin, explicit LAN bind + peer subnet checks, no forwarded headers/CORS.
   Do not expose through a proxy or router port-forward.
5. Enable the socket/service only after Riley's device approval and review. The
   normal web process refuses root. Account checks are fixed to `mirror`; no
   root password, PAM session, password change or shared SSH lockout stack.
   PAM authenticate + account management must both succeed; locked, empty or
   expired passwords refuse. Actual PAM and on-device account policy are NOT
   hardware-tested here. Root helper is compiled locally only, never run as root.

The Unix socket is under a non-group-writable service directory and permits the
Mirror user. Both sides verify SO_PEERCRED. Main daemon failure drops cards and
sessions; durable grants survive. The service does not authorize device writes.
Per-peer/global login/key request limits are bounded. A self-signed certificate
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
