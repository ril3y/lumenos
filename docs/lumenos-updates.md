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
  `lumenos-release`). openssh-client is already in the image, so the check
  adds no new crypto library.
- The channel file pins the release manifest by sha256. The manifest pins the
  archive and every file inside it by sha256 and size, so one signature
  covers every byte.
- The trusted keys are in `/usr/share/lumenos/update/allowed_signers`, in the
  read-only image. To rotate a key, ship the new key in an image update and
  only then sign with it.
- The private key never goes on a device or into git. It is kept offline and
  in the GitHub Actions secret `LUMENOS_UPDATE_SIGNING_KEY`.
- Only https is allowed. Downgrades are refused: a channel file can never
  move a device to a version older than the one it runs. A version that
  failed its health check is remembered as bad and is not retried.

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
- `apply` and `rollback` hold an exclusive lock (`/var/lib/lumenos-update/lock`),
  so the timer and an operator cannot interleave staging, pruning or switching.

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
