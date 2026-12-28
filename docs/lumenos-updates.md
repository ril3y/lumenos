# LumenOS updates

LumenOS updates in three layers. Each layer can ship on its own schedule, and
each has its own rollback. A UI fix should never need a reboot. A kernel fix
should never risk leaving a Mirror without a working system.

| Layer | What it carries | How it installs | Reboot | Rollback |
|---|---|---|---|---|
| 1. UI | web UI (`www/`) and its Python feeders (`lib/`) | side by side in `/opt/lumenos/ui/<version>`, then a `current` symlink swap | no | automatic on a failed health check; `lumenos-update rollback` |
| 2. GPU userspace | Mesa builds, the GC520 player | side by side in `/opt/lumenos/<component>/<version>`, then a graphics-profile switch | no (compositor restart) | automatic fallback to the `stock` profile |
| 3. Image | kernel, modules, DTB, Debian base, system services | whole read-only root written to the inactive A/B slot | yes | U-Boot boot counter returns to the old slot |

Layers 1 and 2 are for frequent, small changes. Anything that touches the
kernel, kernel modules (the GPU kernel driver included), the DTB or the
Debian base is a layer-3 image update.

## What no update ever touches

- boot0/boot1 and the bootloader. The image layer changes only the U-Boot
  environment variables that select a slot.
- Per-unit data: the amp DSP coefficients and the firmware extracted from this
  Mirror's own vendor partitions, the Wi-Fi/BT calibration, SSH host keys,
  `/etc/lumenos/*.conf` written by first boot, and user data.
- The vendor Android partitions.

Per-unit data lives in the writable data area (see Layer 3). Release payloads
are generic and identical for every Mirror. A payload that contains anything
unit-specific is a release bug.

## Trust model

- Every channel file is signed with an OpenSSH ed25519 key, and the device
  checks it with `ssh-keygen -Y verify` (namespace `lumenos-update`, identity
  `lumenos-release`). The whole-system OS channel (`lumenos-os-update`,
  docs/lumenos-ab-updates.md) uses the same key in its own namespace
  `lumenos-os-update`, so a UI channel signature can never pass as an OS channel
  signature or the reverse. openssh-client is already in the image, so the check
  adds no new crypto library.
- The channel file pins the release manifest by sha256. The manifest pins the
  archive and every file inside it by sha256 and size, so one signature
  covers every byte.
- The trusted keys are in `/usr/share/lumenos/update/allowed_signers`, in the
  read-only image. To rotate a key, ship the new key in an image update and
  only then sign with it.
- The private key never goes on a device or into git. It is kept offline and
  in the GitHub Actions secret `LUMENOS_UPDATE_SIGNING_KEY`.
- Forks use their own key: see [release-trust.md](release-trust.md#publish-your-own-fork),
  which also covers the installer's release statement and rotating a lost key.
- Only https is allowed. Downgrades are refused: a channel file can never
  move a device to a version older than the one it runs. A version that
  failed its health check is remembered as bad and is not retried.

## Release notes (signed, optional)

A channel file (UI `ui-<channel>.json` or OS `image-<channel>.json`) may carry a `notes`
object. It is inside the signed bytes, so it is exactly as trusted as the version and hashes;
the device validates it only after the signature check, and a channel with invalid notes is
refused as a whole (nothing is installed and nothing unverified is shown).

```json
"notes": {
  "title": "Calmer clock",
  "items": ["Clock face uses less power", "Weather card retries when offline"]
}
```

| Rule | Limit |
|---|---|
| keys | `title` (required) and `items` (optional, default `[]`); any other key refuses the channel |
| `title` | string, 1–80 characters |
| `items` | list of at most 20 strings, each 1–160 characters |
| text | one trimmed line: no leading/trailing spaces, no control, format (bidi overrides, zero-width) or line/paragraph separator characters (Unicode categories `C*`, `Zl`, `Zp`) |
| size | the whole object at most 8192 bytes as ASCII-escaped JSON |

Notes are plain text. A page must render them as text (`textContent`, never `innerHTML`);
the device never interprets markup, so `<b>` arrives as the four characters `<b>`.
Channel files without `notes` are still accepted (old releases); readers see `null`.

The OS channel can also carry `components` (see
[lumenos-ab-updates.md](lumenos-ab-updates.md#status-and-release-notes)). The UI channel's only
component is the UI itself, so it has none; its top-level keys are not otherwise restricted
(the release workflow already adds `channel` and `min_interval_hours`).

Producing notes, before signing:
- `scripts/release-notes.py from-changelog CHANGELOG.md --version 1.4.0 --out notes.json` takes
  the `## 1.4.0` section (`## v1.4.0`, `## [1.4.0] - 2026-12-24` and `## 1.4.0 - Title` also
  work; text after the version is the title, else `--title`, else `LumenOS 1.4.0`). Every `-`
  or `*` bullet in the section, sub-headings included, is one item.
- `scripts/release-notes.py add dist/ui-stable.json --notes notes.json` puts them into an
  unsigned UI channel (it refuses one that already has a `.sig`). In the lumenos-ui release
  workflow this goes between `release/channel.py` and `release/sign.sh`.
- `scripts/make-os-channel.py ... --notes notes.json` (or `--changelog CHANGELOG.md`) for the OS.

Both tools validate with the updater's own `release_notes()`, so a file they accept is a file
a Mirror accepts.

## Status document (for the owner page)

Each updater writes a small public JSON document at every step, and prints it with
`status --json` (no other arguments are needed besides the UI's optional `--component`):

| Updater | File | Command |
|---|---|---|
| UI | `/var/lib/lumenos-update/status-ui.json` | `lumenos-update status --json` |
| OS | `/lumenos/userdata/os-update/status.json` | `lumenos-os-update status --json` |

The file is root-owned, mode 0644, written with the same fsync-rename-fsync as the state file,
and holds no secrets: `last_error` is one line of at most 200 characters with URL credentials
and query strings removed and every absolute path cut to its last part. `status --json` reads
only this file (no config, lock or control block), so it answers while an apply is running.
If no step has run yet it prints a blank document with `phase: "idle"` and `current` filled
in. Plain `status` (no `--json`) is unchanged: it still prints `{installed, state}` for the
control component.

```json
{
 "schema": 1,
 "component": "ui",
 "phase": "downloading",
 "result": null,
 "current": "1.3.2",
 "available": "1.4.0",
 "known_bad": false,
 "notes": {"title": "Calmer clock", "items": ["Clock face uses less power"]},
 "installed_notes": null,
 "components": [{"name": "ui", "from": "1.3.2", "to": "1.4.0"}],
 "file": "lumenos-ui-1.4.0.tar.gz",
 "bytes_done": 1048576,
 "bytes_total": 2621440,
 "last_error": null,
 "last_check": 1798136929,
 "phase_started_at": 1798136930,
 "updated_at": 1798136932,
 "op_id": "5f0c3a7e9b2d4c61a8e7f3b1c9d2e4a6",
 "boot_id": "0b6e3c52-8f1a-4d7e-9c2b-5a4f6e8d1c3b",
 "monotonic_ms": 812345
}
```

Fields (all always present; times are Unix seconds):

| Field | Meaning |
|---|---|
| `schema` | `1`. A reader refuses any other value. |
| `component` | `"ui"` or `"os"` |
| `phase` | where the updater is now (table below) |
| `result` | outcome word of the last run, or `null` while a run is in progress: `checked`, `up-to-date`, `known-bad`, `deferred` (outside `INSTALL_HOURS`), `installed` (UI), `staged`/`committed`/`trial-pending`/`unhealthy`/`trial-failed`/`interrupted` (OS), `rolled-back`, `rollback-failed`, `error` |
| `current` | version running now, or `null` if unknown |
| `available` | newest signed version seen, or `null` before the first check |
| `known_bad` | `true` when `available` failed before and will not be retried; do not offer it |
| `notes` | verified notes of `available` (shown **before** applying), or `null` |
| `installed_notes` | verified notes of `current`, or `null` |
| `components` | `[{name, from, to}]` for the update on offer or just done; `[]` when up to date. `from` is `null` when the installed side is unknown |
| `file`, `bytes_done`, `bytes_total` | download progress, only during `downloading`/`verifying`, else `null`. Written at most once a second and at the end. OS totals cover all four slot files |
| `last_error` | short sanitized error of the last failure, else `null` |
| `last_check` | when the channel was last fetched |
| `phase_started_at`, `updated_at` | when this phase began, when the file was last written (wall clock: display only) |
| `op_id` | the owner job that wrote it (`LUMENOS_UPDATE_OP_ID`, 32 hex, set only by the root control worker), or `null` for a timer, boot-ok or operator run |
| `boot_id` | kernel boot id of the writing boot (`/proc/sys/kernel/random/boot_id`), or `null` |
| `monotonic_ms` | CLOCK_MONOTONIC at the write, in ms: orders writes within one boot without trusting the wall clock |

Phases:

| Phase | UI | OS |
|---|---|---|
| `idle` | nothing has run yet | same |
| `checking` | fetching and verifying the channel | same |
| `available` | a newer signed version exists (also when `deferred` or `known_bad`) | same |
| `up_to_date` | `available` is not newer than `current` | same |
| `downloading` | archive download | slot files, one after another (`file` names each) |
| `verifying` | archive hash and per-file checks | fsync and rename of the staged slot |
| `staged` | release unpacked, not active yet | slot written, trial armed (with `--no-reboot` it stays here) |
| `rebooting` | — | rebooting into the trial, or after an unhealthy trial boot (`result: unhealthy`) |
| `trial` | new version active, health check running | trial boot, waiting for the health units |
| `committed` | new version kept | trial slot made active |
| `failed` | `last_error` says why; nothing changed, or (with `rollback-failed`) the restore failed too | same; `result: interrupted` when a boot finds a step that never finished |
| `rolled_back` | health check failed, previous version restored | trial failed, back on the old slot |

An operator `lumenos-update rollback` also ends in `rolled_back` (`result: rolled-back`,
`last_error: null`).

The verified notes are also kept in the 0600 state file, which stays the source of truth:
the UI record gains `available_release`, `installed_release` and `previous_release`, each
`{"version": ..., "notes": {...} | null}` (so a rollback shows the right notes); the OS state
gains `available_release` and `installed_release`, each `{"version", "notes", "components"}`.

A page polls `status --json` (once a second during `downloading`..`trial` is plenty) and shows:
`current` → `available`, the `components` list, `notes` as a title and bullet list, a progress
bar from `bytes_done`/`bytes_total`, and `last_error` on `failed`/`rolled_back`. The OS
reboots itself after `rebooting`, so the page should expect the connection to drop and resume
polling; the next document it gets is `trial`, then `committed` or `rebooting` again.

The owner site's Updates view is that page: the control server's root helper runs both
`status --json` commands, re-validates the documents and serves them in `GET /owner/updates`
(`ui.progress`, `os.progress`); see services/lumenos-control/server/README.md.

## Platform contract

A layer-1 or layer-2 release declares the `platform_api` it needs. Each image
lists the APIs it supports in `/usr/share/lumenos/update/platform.json` (for
example `{"ui_api": [1]}`). If the release needs an API the image does not
support, the device refuses it and keeps the current version. Bump the UI's
`PLATFORM_API` when the UI starts to depend on something new in the image:
a feed path, a server behaviour, a unit name or a Cog feature. An image that
adds such a feature adds the new API number to its list.

Current numbers: API 1 is the static kiosk; API 2 adds the control component
(owner/agent API, `/api/display` feed and dismissal proxy); API 3 adds face
delivery (control `GET /face` + `face_tag`, the `lumenos-web` `/api/face` proxy
with preview `expires_in_ms`). The image declares `[1, 2, 3]`; older UIs keep
working. `image/prepare-ui-release.py` refuses an API 2 release unless the
validated control component serves it, and an API 3 release unless both the
control component (`serves_ui_api` in its receipt) and the installed web
component (`serves_ui_api`, exact `lumenos-web` bytes) serve API 3.

## Hosting: GitHub Releases

| Component | Repo | Stable URL the device polls |
|---|---|---|
| UI | `ril3y/lumenos-ui` | `releases/latest/download/ui-stable.json` (+ `.sig`) |
| GPU userspace | `ril3y/lumenos` (or a `lumenos-gpu` repo) | `gpu-stable.json` |
| Image | `ril3y/lumenos` | `image-stable.json` |

A tag `vX.Y.Z` publishes a stable release. `vX.Y.Z-beta.N` publishes a GitHub
prerelease and a `ui-beta.json`. Devices poll the URL for their configured
channel. GitHub's `releases/latest` never points at a prerelease, so the
stable URL is safe. Image releases will exceed GitHub's 2 GiB per-asset limit
only if the compressed root grows past it. At about 1 GiB today it fits, and
it can be split into chunks if it ever doesn't.

## Layer 1: the UI (built)

- The source is the standalone repo `lumenos-ui`, split with full history from
  `ui/lumenos-ui`. The old Qt prototype is kept on the `qt-prototype` branch.
- `release/build.py` builds a reproducible archive from a runtime allowlist
  only (no tests, previews or generated JSON), plus a manifest.
- `.github/workflows/release.yml`: on a tag, it tests, builds, signs and
  publishes.
- On the device, `services/lumenos-update/lumenos-update` does the following:
  1. fetches the channel file and its `.sig`, and verifies the signature;
  2. checks the platform API, the version order and the known-bad list;
  3. downloads the manifest and the archive, and checks the hashes;
  4. extracts into a staging directory. Only regular files under `www/` and
     `lib/` that the manifest lists are accepted; links, `..` paths and extra
     files are rejected;
  5. fsyncs, then renames the staging directory to `/opt/lumenos/ui/<version>`;
  6. swaps the `current` symlink atomically;
  7. restarts the UI units;
  8. runs the health check. `lumenos-web` must serve the new `index.html`
     byte for byte, and `lumenos-kiosk` must still be active after it settles;
  9. on failure, swaps back to the previous version, restarts the units and
     marks the version bad.

  It keeps the current version and the previous one, and prunes the rest.
- `lumenos-update.timer` runs daily with a random delay. Downloads happen at
  any hour, but installs wait for `INSTALL_HOURS` (default 02–05 local time).
  `lumenos-update apply --now` installs immediately.
- Host tests: `python3 -m unittest discover -s tests -p 'test_lumenos_update.py'`.

### Failure handling

- A release must contain `www/index.html`; anything else is refused before it
  is activated.
- Before switching `current`, the updater records `pending: {version,
  previous}` in its state. Any failure during activation (exception, failed
  restart, timeout, unhealthy) restores `previous`, and so does a crash or power
  loss: the next run sees `pending` and undoes it first. The failed version is
  added to `bad_versions` and never retried.
- Activation and restoration both actively `restart` the web server and kiosk
  (reset-failed first). The feeders restart only if they were running.
  Restoration is health-checked too: if it also fails, the result is
  `rollback-failed` (exit 3, unit failed) with both errors in `status`, never a
  silent "rolled-back". A plain rollback exits 2.
- `check`, `apply` and `rollback` first take the shared update mutation lock
  (`/run/lumenos-update/mutation.lock`, also taken by every `lumenos-os-update` mutation),
  then this updater's own (`/var/lib/lumenos-update/lock`), so no timer, owner job or
  operator can interleave staging, pruning or switching, and the UI and OS updaters never
  run at once. A held lock exits 75 (nothing changed).

### Image integration (done, branch image-integration-claude)

- `prepare-ui-release.py` installs the pinned release (lock schema 2) into
  `/opt/lumenos/ui/<version>` with a `current` link, using the updater's
  verifier. The image ships a known-good factory UI version.
- `lumenos-web` resolves `current` once at start and serves `current/www`
  against that release's manifest. The feeder units run `current/lib`.
- The image installs `lumenos-update`, its units, `update.conf`,
  `platform.json` and `allowed_signers`, and enables the timer.
- Still to do: once roots are read-only (Layer 3), `/opt/lumenos/ui` and
  `/var/lib/lumenos-update` move to the writable data area.

## Layer 2: GPU userspace (next)

The same updater, as a second component. A GPU release is a Mesa build (or the
GC520 player) installed into `/opt/lumenos/mesa/<version>`. Activating it means
pointing the graphics profile at the new version, restarting the compositor,
and checking that Weston and the kiosk come up and that the GL renderer string
is the expected one. A failure returns to the previous profile, and in the
worst case to `stock` (Debian Mesa). This depends on the image owner's work to
make Mesa 26 the default with a stock fallback. The current image check
(`check-image-profile.py`) requires `stock`, and that must change first.

GPU kernel drivers (etnaviv, imx-drm, CMA size) are in the kernel, so they
are layer 3.

## Layer 3: A/B images (design; option A chosen)

> Superseded by the concrete design in [lumenos-ab-updates.md](lumenos-ab-updates.md).

Read-only, compressed A/B roots, plus a separate writable data area. All of
it lives inside the existing userdata partition, so the vendor GPT is not
changed.

```
userdata (~5.8 GB)
  ├─ root A   erofs (lz4hc), ~1.2 GB slot   read-only
  ├─ root B   erofs (lz4hc), ~1.2 GB slot   read-only
  └─ data     ext4, the rest (~3.3 GB)      /var, /home, /etc overlay upper,
                                            /opt/lumenos (layers 1-2), unit data
```

How the slots are laid out inside userdata (a nested partition table, LVM, or
fixed offsets) is still open. Whatever is chosen must be derived from the
partition the device actually has, not from this unit's sizes.

- Boot: `boot_b` (the vfat MIRRORBOOT) holds two kernel/DTB/initramfs sets,
  one per slot. The U-Boot environment selects the slot with
  `lumenos_slot=a|b` and counts tries with `bootcount`/`bootlimit` and
  `upgrade_available`. If a new slot fails to boot `bootlimit` times, U-Boot
  falls back to the old slot.
- A small initramfs mounts the erofs root, mounts the data area, and puts an
  overlay over `/etc`, so first-boot configuration lives in data, not in the
  image.
- Update: download the root image for the inactive slot, verify it against
  its signed manifest, write it with a streaming hash check, then write the
  new kernel set for that slot, flip `lumenos_slot`, and set
  `upgrade_available=1`. After the reboot, a `lumenos-boot-ok` unit runs only
  when Weston, networking and SSH are healthy. It clears `upgrade_available`
  and resets the counter. Until then, the old slot stays bootable.
- Tooling: RAUC already implements this (signed bundles, A/B slots, U-Boot
  boot counting, adaptive/delta downloads) and is packaged in Debian. It is
  the recommended way to do this rather than writing our own. The UI
  updater's signing and channel conventions are kept for layers 1–2.
- lemonshatter installs the first image into this layout and writes the
  per-unit firmware into the data area. After that, the device updates
  itself without lemonshatter.
- Migration: Mirrors with today's single ext4 root need one more
  lemonshatter install to reach the A/B layout.

## Release flow summary

```
lumenos-ui tag v1.4.0 ──► GitHub Actions: test, build, sign ──► Release assets
                                                                    │
Mirror: lumenos-update.timer ──► ui-stable.json + .sig ─────────────┘
          verify ─► stage ─► swap current ─► restart ─► health ─► keep / roll back
```
