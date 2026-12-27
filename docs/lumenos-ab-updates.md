# A/B OS updates (layer 3): design for review

Status: **design, not implemented.** This replaces the outline in
[lumenos-updates.md](lumenos-updates.md#layer-3-ab-images-design-option-a-chosen). Each fact below
is marked **verified** (with its source) or **to verify on hardware**.

## Constraints

| Fact | Status |
|---|---|
| boot0 is HAB-signed and the fuses are closed. The Mirror's own U-Boot can't be replaced, and nothing here writes boot0/boot1. | verified: boot-chain-anatomy.md |
| U-Boot is 2020.04 (NXP tree, built 2021-04-15). | verified: boot0 strings |
| No built-in boot counting: `bootcount`, `bootlimit`, `altbootcmd` and `upgrade_available` are absent. | verified: boot0 strings |
| It has `saveenv`, `setexpr`, `itest`, `source`, `fatload`, `ext4load`, `ext4ls`, `ext4write`, `crc32` and `unzip`, but no `fatwrite`. | strings only (help text is compiled out); **to verify on hardware** |
| The environment is one 4 KiB copy at user-area offset 4 MiB, with no redundant copy. Its bootcmd is `mmc dev 2 && fatload mmc 2:4 0x40800000 /boot.scr && source 0x40800000`. lemonshatter writes exactly this approved record. | verified: lemonshatter `device-core/src/environment.rs` |
| `boot_b` (partition 4) is a 64 MiB FAT holding `Image`, the DTB and `boot.scr`. Our kernel `Image` is 41.5 MB, so two uncompressed kernel sets do not fit there. | verified |
| `userdata` (partition 9) holds today's single ext4 root. Its size varies between units (5.8 to 6.3 GB seen), and the vendor GPT must not change. | verified: two backups |
| The kernel has loop, an initramfs, squashfs (zlib only) and ext4 built in. Overlay is a module. EROFS is not built. | verified: kernel/kernel.config |

## Decisions

### 1. The environment is never written after install

`saveenv` on a single-copy environment is the one write here that a power cut could turn into a
Mirror that boots the vendor default. So boot counting does **not** use the environment. The record
lemonshatter writes at install stays the only environment ever written. All A/B logic lives in
`boot.scr`, on the FAT partition, which only Linux updates.

### 2. All slots live in one ext4 filesystem on `userdata`

```
userdata (whole partition, any size) = ext4 "LUMENOS"
  /slots/a/{Image, imx8mm-mirror.dtb, initrd, root.img, slot.json}
  /slots/b/{...}
  /slots/a/var/{upper,work}  /var's writable layer for slot a only; deleted with the slot
  /data/<dir>/{upper,work}   writable, per-unit, shared by both slots: etc home root opt/lumenos
                             usr/lib/firmware var/log var/lib/{lumenos,NetworkManager,bluetooth,systemd}
```

- Size comes from the partition the Mirror actually has. There are no offsets and no nested
  partition table.
- An update is ordinary file writes into the inactive slot's directory: write to `.staging`, fsync,
  rename.
- Roots are read-only images. EROFS with lz4hc means a kernel change (`EROFS_FS=y`); the
  alternative, squashfs with zstd, also needs a config change. The first A/B image therefore ships a
  kernel built with `EROFS_FS=y` and `OVERLAY_FS=y`. After that, the kernel updates through A/B
  like everything else.
- U-Boot reads the kernel, DTB and initramfs with `ext4load mmc 2:9 /slots/<x>/...`, so `boot_b`
  only needs `boot.scr`. **To verify on hardware:** that this U-Boot reads an ext4 made with our
  `mkfs` features. Plan B: gzipped kernel sets on `boot_b` (`unzip`; two × ~18 MB fits).

### 3. The boot counter is a raw control block in the last MiB of `userdata`

- The installer makes the ext4 **1 MiB smaller than the partition**. Two 512-byte copies of a
  control block sit in that tail: copy 0 at partition end − 1 MiB, copy 1 at end − 512 KiB. They
  are outside the filesystem, and far enough apart that one device write can't tear both. Each copy
  has a sequence number, and the valid copy with the higher one wins.
- **Not sectors 0–1** (the first design). On a 4 KiB-block ext4 those share block 0 with the
  superblock, and Linux 6.18 writes that whole 4 KiB buffer on every superblock commit
  (`ext4_load_super` keeps it, `ext4_commit_super` submits it). Found by code-lulu in the review of
  d4bcf3b. The U-Boot sandbox test now also checks that `boot.scr` never writes the ext4's first
  4 KiB.
- The initramfs refuses a filesystem that reaches into the reserved tail. `mirror-firstboot` never
  grows the filesystem on A/B.
- Fields: magic `LMAB`, version, `active` (a/b), `trial` (none/a/b), `tries_left` and `seq`. Each
  copy ends with the bitwise complement of its 12-byte header and a second magic. A CRC was
  rejected because whether `crc32`'s destination is an address or a variable depends on
  `CONFIG_CRC32_VERIFY` (verified in the 2020.04 source, `cmd/mem.c`), which we can't see in the
  stock build. The complement needs only `setexpr` XOR and `itest`. Implemented:
  `services/lumenos-ab/lumenos-abctl` and `image/ab/make-boot-script.py`.
- `boot.scr` does this:
  1. `mmc read` each copy on its own (one unreadable copy leaves the other usable), and validate
     both (both magics, the complement, field rules).
  2. If `trial` is set and `tries_left > 0`: decrement it and `mmc write` the **older** copy (so
     the other copy stays intact). Boot the trial slot only if that write succeeded; otherwise boot
     `active`, so a slot whose tries can't be counted is never booted.
  3. If `trial` is set and `tries_left == 0`: boot `active`. Linux sees the failed trial and records
     it.
  4. Otherwise boot `active`.
  5. **Fallback is only trial → active.** If a counted trial's files fail to load, boot `active` in
     the same boot. The active slot **never** falls back to the other slot, because that slot may be
     an exhausted trial, one whose counter write failed, or a cleared failed one. If the active slot
     can't load, nothing boots. (code-lulu reproduced the earlier "either slot falls back" rule
     booting an uncounted trial forever.)
  6. **`seq` never wraps.** `boot.scr` doesn't advance a counter at `ffffffff`, so that boot uses
     `active`. Linux refuses a write past it, and refuses to start a trial within 1024 of it. The
     earlier wrap to 0 made the new copy always lose (code-lulu, real sandbox).
- On the running system, Linux finds the control block from the **mounted** `/lumenos/userdata`:
  the partition whose device number backs that mount (via `/sys/dev/block`), never a
  `by-partlabel` alias, which another disk could own (code-lulu). On the open fd it then checks:
  that this fd is that block device, that its ext4 UUID equals `lumenos.datauuid`, and that the
  filesystem stops short of the reserved tail. `--device` is only for the installer
  (`init` requires it) and diagnostics. In QEMU, with a decoy disk attached first whose partition is
  also named `userdata` and whose control block is in the same trial state, a healthy boot committed
  the real disk and left the decoy unchanged.
- Linux does every read-compute-write-read-back inside one `Transaction`: one fd under an exclusive
  `flock`. Before writing, it re-reads and refuses if the block changed since the decision. The
  updater, `lumenos-boot-ok` and status all go through it.
- The installer zero-fills the reserved tail, then runs `lumenos-abctl init`, which refuses
  non-empty copies. lemonshatter's attestation of the prepared userdata must cover the tail.
- **Assumption, unproven until hardware:** that a power cut during one 512-byte write damages
  nothing 512 KiB away.
- **To verify on hardware:** that `mmc read`/`mmc write`, `setexpr.b`/`setexpr.l` with `*addr`
  memory reads, and `crc32 … *addr` work in this U-Boot. If `mmc write` isn't available, the fallback
  is `ext4write` into a counter file, which is weaker because U-Boot does not replay the ext4
  journal.

### 4. Initramfs

The initramfs is one static C program, `/init` (`image/ab/initramfs/init.c`), with no shell and no
modules. `image/ab/build-initramfs.py` packs it reproducibly (same bytes every build). `/init`:
- reads `lumenos.slot=a|b` and `lumenos.datauuid=<ext4 UUID>` (both required) from the kernel
  command line. `boot.scr` bakes in the UUID of the filesystem the installer made;
- waits up to 10 s for exactly one partition holding an ext4 with that UUID, and mounts it. It
  never takes "the first partition named userdata", because a removable disk could carry that
  name and be seen first (code-lulu). Two matches, or a filesystem reaching into the control area,
  fail;
- opens `/slots/<x>/root.img` without following links or blocking, requires a non-empty regular
  file (a FIFO used to hang the boot; code-lulu), and loop-mounts it read-only as squashfs or
  erofs;
- gives `/var` a writable layer **per slot** (`/slots/<x>/var`). A new slot then never sees the old
  slot's package database or caches, because the updater deletes that layer with the slot;
- overlays the directories that carry over between slots, with their layers in `/data/<dir>/`:
  `etc`, `home`, `root`, `opt/lumenos`, `usr/lib/firmware` (the per-unit Wi-Fi/BT files), `var/log`, and `var/lib/{lumenos,NetworkManager,bluetooth,
  systemd}`. Image defaults stay visible under local changes. The `var/...` ones are created if
  the image lacks them, so a service that makes them later still persists;
- moves `userdata` to `/lumenos/userdata` in the new root, switches root and runs `/sbin/init`.

Known limit: local edits in `/etc` keep shadowing that file in a new slot (no three-way merge).
Image-managed settings should therefore live under `/etc/*.d/` drop-ins or `/opt/lumenos`, not in
edited copies of image files.

On any failure it prints one `lumenos-init: FAILED ...` line and reboots after 10 s, so the boot
counter moves a failing trial back to the active slot.

The kernel profile `mirror-cma256-ab1` builds in everything `/init` needs: loop, overlay, squashfs
with zstd, erofs and ext4.

Tested in QEMU (`tests/test_ab_initramfs_qemu.py`, needs `LUMENOS_AB_KERNEL`): the real ab1 Mirror
kernel boots on QEMU's virt machine because it has virtio, PCI and PL011 built in. The test boots
each slot from a GPT disk and checks:
- that the root is read-only;
- that `/etc` and `/var` are writable;
- that a change made under slot a persists across reboot and is seen by slot b;
- that `/var` is per slot (slot b doesn't see slot a's `/var/lib` file) while `/var/log` and
  `/var/lib/NetworkManager` carry over. A mutant `/init` with a shared `/var` fails this check;
- that a missing slot argument or a missing data partition fails and reboots;
- that a decoy disk, seen first and holding a partition named `userdata`, is ignored. The old
  name-based `/init` fails this test;
- that a second filesystem with the same UUID, a filesystem reaching the control area, a FIFO
  `root.img` and a symlinked `root.img` each fail and reboot.

First-boot configuration, the per-unit firmware and the UI and GPU layers (layers 1–2) all live in
`/data`, so a new slot keeps them.

### 5. Updater: `lumenos-os-update` (implemented)

`services/lumenos-ab/lumenos-os-update` imports the UI updater's trust code: the ed25519 channel
signature (same keys, but its own `ssh-keygen -Y` namespace `lumenos-os-update`; the UI channel
keeps `lumenos-update`, and a signature made for one never verifies as the other), strict JSON,
https only, no downgrades, a list of bad versions and a lock. The pure checks on a channel body
and on `slot.json` (`parse_channel`, `validate_slot_manifest`: exact `{bytes, sha256}` rows,
`bytes` an int 1..4 GiB, never a bool) are the same functions `scripts/make-os-channel.py` runs
before it writes a channel. Its state lives on userdata in `/os-update/`, outside both slots, so it survives a slot
change. The steps:

1. Refuse if a trial is pending, or if the running slot isn't the active one.
2. Fetch the channel (`OS_CHANNEL_URL`, default `image-stable.json` on `ril3y/lumenos`) and its
   signature. Require `component: os` and `layout: ab-1`, matching the slot's
   `/usr/share/lumenos/layout`. Fetch the pinned `slot.json` and require exactly `Image`,
   `imx8mm-mirror.dtb`, `initrd` and `root.img`, each with a sha256 and a size.
3. Delete the inactive slot (nothing points at it), check free space, and stream each file into
   `/slots/.staging-<x>`, hashing as it goes. Exact size and hash, or the staging is removed. Save
   `slot.json`, the signed channel and its signature beside the files; the installed version is read
   from there. fsync, then rename to `/slots/<x>`.
4. Start a trial: `trial=<x>`, `tries_left=3`. Reboot inside `INSTALL_HOURS`, or at once with
   `--now`.
5. On every boot `lumenos-boot-ok.service` runs (`lumenos-os-update boot-ok`).
   - On a trial boot it waits up to `OS_HEALTH_WAIT` (300 s) for `OS_HEALTH_UNITS`: the screen path
     (`lumenos-compositor`, `lumenos-kiosk`), plus `lumenos-web`, `NetworkManager` and `ssh`. If
     they're healthy it makes the trial slot active. If not, it reboots, which uses a try. code-lulu
     showed that the first version kept a trial with a dead compositor and kiosk.
   - On the active slot after a failed trial, it clears the trial and adds that version to
     `bad_versions`, so it's never retried. A newer version is still taken.
   - Power-loss order: a failure is saved to `bad_versions` **before** the trial is cleared from the
     control block. A cut in between repeats the step on the next boot (code-lulu reproduced the
     opposite order losing the record). A commit writes the block first, and the next boot
     reconciles a commit whose state save was cut off.
6. A hung trial: the slot sets systemd's `RuntimeWatchdogSec=60s` on the built-in i.MX watchdog.
   That bounded recovery is a **hardware qualification item**; building the driver in doesn't prove
   it (code-lulu).

Tested:
- `tests/test_lumenos_os_update.py` covers signed staging, commit, three unhealthy boots then
  fallback and known-bad, a corrupt or oversized download, a bad signature or wrong layout, a
  pending trial, and an interrupted staging. A mutant that skips the health check fails it.
- In QEMU, the real slot with real systemd, from a disk whose control block says trial=b:
  - with failing health units, `lumenos-boot-ok` rebooted and left the counter for `boot.scr`;
  - with healthy units, it committed: `active=b`, no trial.

### Status and release notes

The OS channel may carry signed `notes` (same rules as the UI; see
[lumenos-updates.md](lumenos-updates.md#release-notes-signed-optional)) and `components`, the
target version of each part the release changes or pins:

```json
{
 "schema": 1, "channel": "stable", "component": "os", "version": "1.1.0", "layout": "ab-1",
 "tag": "lumenos-1.1.0", "base_url": "https://github.com/ril3y/lumenos/releases/download/v1.1.0/",
 "slot": {"url": "https://github.com/ril3y/lumenos/releases/download/v1.1.0/slot.json",
          "bytes": 1534, "sha256": "<64 hex>"},
 "components": {"kernel": "6.18.3-lumenos-ab1", "rootfs": "1.1.0", "ui": "1.4.0"},
 "notes": {"title": "Kernel 6.18.3", "items": ["Wi-Fi reconnects after sleep", "Camera starts faster"]}
}
```

`components` is optional; when present it is a non-empty object whose keys are some of
`kernel`, `rootfs`, `ui`, `gpu` (any other key refuses the channel) and whose values match
`^[0-9A-Za-z][0-9A-Za-z.+~:_-]{0,63}$`. The release does not know what a Mirror runs, so it
carries only targets. The device works out `from` itself: the installed slot keeps the
channel it was staged from (`/slots/<x>/channel.json`, verified then), and its `components`
are the `from` side. A part the old channel did not list shows `"from": null`.

`lumenos-os-update` writes `/lumenos/userdata/os-update/status.json` (0644, the directory
stays 0700 and root-only) at each step of `check`, `apply` and `boot-ok`, and
`lumenos-os-update status --json` prints it. The schema and phases are the shared ones in
[lumenos-updates.md](lumenos-updates.md#status-document-for-the-owner-page). Mid-download:

```json
{
 "schema": 1,
 "component": "os",
 "phase": "downloading",
 "result": null,
 "current": "1.0.0",
 "available": "1.1.0",
 "known_bad": false,
 "notes": {"title": "Kernel 6.18.3", "items": ["Wi-Fi reconnects after sleep", "Camera starts faster"]},
 "installed_notes": null,
 "components": [
  {"name": "kernel", "from": "6.18.2-lumenos-ab1", "to": "6.18.3-lumenos-ab1"},
  {"name": "rootfs", "from": "1.0.0", "to": "1.1.0"},
  {"name": "ui", "from": null, "to": "1.4.0"}
 ],
 "file": "root.img",
 "bytes_done": 214958080,
 "bytes_total": 581431296,
 "last_error": null,
 "last_check": 1798136929,
 "phase_started_at": 1798136930,
 "updated_at": 1798137012
}
```

After the trial boot is kept: `"phase": "committed"`, `"result": "committed"`,
`"current": "1.1.0"`, `"installed_notes"` = the notes above, `components` unchanged (what
this update changed), transfer fields `null`. The OS sequence is:

```
check:   checking -> available | up_to_date | failed
apply:   checking -> downloading -> verifying -> staged -> rebooting        (reboot)
boot-ok: trial -> committed
         trial -> rebooting (result unhealthy; uses a try)  ... tries run out ...
         rolled_back (result trial-failed, known_bad true; back on the old slot)
any step: failed (last_error); a later boot that finds checking/downloading/verifying/
          staged/rebooting/trial with no trial armed records failed, result interrupted
```

`apply` while a trial is armed leaves the phase alone and sets `result: trial-pending`.
`check` now also saves what it found (under the updater lock, so it answers "another
lumenos-os-update is running" during an apply; read `status --json` instead).

Every mutation (`check`, `apply`, `boot-ok`) first takes the shared update mutation lock
`/run/lumenos-update/mutation.lock` (the UI updater takes the same one), then its own
`/lumenos/userdata/os-update/lock`: a UI timer run can never overlap an OS install. `check`
and `apply` exit 75 at once when it is held; `boot-ok` waits up to 15 min for it and
`lumenos-boot-ok.service` retries on 75, so a trial is never left unjudged.

#### Layout receipt (owner page admission)

After its verdict (commit, cleared failed trial, or a plain boot), `boot-ok` re-reads the
control block and writes `/run/lumenos-os-update/layout.json` (tmpfs, root, 0644):

```json
{"schema": 1, "layout": "ab-1", "boot_id": "<this boot>", "booted": "a",
 "control": {"active": "a", "trial": null, "tries_left": 0, "seq": 4}, "written_at": 1798136929}
```

It is written only when the layout marker says `ab-1` and the block shows the booted slot
active with no trial; a failed write never fails boot-ok. The owner control server offers
OS updates only while this receipt names the running boot (plus the marker, kernel slot,
pinned updaters and mounted userdata); see services/lumenos-control/server/README.md,
"Owner Updates view". A single-root system never has one.

The receipt admits this boot's layout; it is not hardware qualification. It does not show
that U-Boot's trial writes and fallback passed hardware tests, so the owner page reports
`hardware_qualified: false` next to any OS install it offers.



A release build now makes the slot itself: `build-system.sh --mode image` ends with the
ab1 kernel and `image/ab/build-release-slot.py` on the image's own rootfs, and
the installer bundle carries it under `image/ab-slot/` (pinned by the archive's
`release-manifest.json`); `image/make-candidate.py` binds it and extracts flat copies for
publishing (see lumenos-build.md, "Release candidate from a fresh build").
From a candidate: `make-os-channel.py --candidate OUT --archive-sha256 H ...`.

`scripts/make-os-channel.py` takes a `build-slot.py` slot directory, re-hashes every file
against its `slot.json`, and writes a new directory with the unsigned `image-<channel>.json`
and a byte-identical `slot.json`:

```
python3 scripts/make-os-channel.py --slot build/slot --version 1.1.0 \
  --base-url https://github.com/ril3y/lumenos/releases/download/v1.1.0/ \
  --changelog CHANGELOG.md --component ui=1.4.0 --out build/os-channel
ssh-keygen -Y sign -f "$KEY" -n lumenos-os-update build/os-channel/image-stable.json
```

`kernel` defaults to `slot.json`'s `kernel_release` and `rootfs` to `--version`; `ui` and `gpu`
are listed only when given. Publish `image-stable.json`, its `.sig`, `slot.json` and the four
slot files under `--base-url`. The tool never reads a key; signing stays the release
workflow's step with the `LUMENOS_UPDATE_SIGNING_KEY` secret.

**Versions and the first update.** The OS release version is a property of the slot, fixed at
build time: `build-system.sh --version 1.2.0` (or `LUMENOS_OS_VERSION`) makes `build-slot.py`
record `"version"` in `slot.json`; without it the slot records `0.0.0-dev.<commit12>`, a
prerelease that sorts below every release. `make-os-channel.py` refuses any `--version` other
than the slot's own, so one set of slot bytes never carries two versions. On the device, a slot
with a saved signed channel reports that channel's version; the installer-written factory slot
has none, so `lumenos-os-update` reads its `slot.json` version instead. A freshly installed
Mirror therefore refuses an older or equal release as its first update; a dev install takes
any release.

**Publishing an OS release** (outward-facing: owner approval). From a candidate built with
`--version`, made with a tag (`make-candidate.py --tag`, the slot's tag):

```
python3 image/prepare-os-release.py OUT --version 1.2.0 --key ~/.config/lumenos-update/KEY \
  --changelog CHANGELOG.md --out build/os-release      # offline: channel, signature, device checks
LUMENOS_OS_CHANNEL_DIR=build/os-release image/publish-candidate.sh OUT NOTES.md
```

`prepare-os-release.py` sets `--base-url` to the release's own download URL, signs with
namespace `lumenos-os-update`, then verifies the signature against the image's
`allowed_signers` and parses the channel with the device's own code. A release version makes
`image-stable.json`; a prerelease (`1.2.0-beta.1`) makes `image-beta.json`; `0.0.0-dev.*` is
refused. `publish-candidate.sh` re-checks the directory (`--check-dir`): exactly one signed
channel for this candidate's tag and `slot.json`. It publishes `image-stable.json` as a normal
`--latest` release, a beta as a pre-release, and after a stable publish it downloads
`releases/latest/download/image-stable.json` and its `.sig` and compares them byte for byte.
That is the URL in `os-update.conf`.

**Shared data is not rolled back.** A fallback to the old slot returns the kernel and root, not
`/etc`, `/home`, `/opt/lumenos` or the shared `/var/lib` state. Rule for image changes: whatever a
new slot writes into shared state must stay readable by the previous slot (additive config, no
in-place format migrations), or the change must wait until the previous slot can't be fallen back
to. The UI under `/opt/lumenos` has its own updater and rollback.

**RAUC is not used.** Its slots are block devices, and its U-Boot backend relies on the environment.
With file slots, a single-copy environment and a signed channel we already run, it would add a
dependency without adding safety.

### 6. Install and migration (lemonshatter)

- A clean install, in this order:
  1. Create the ext4 on `userdata`, **1 MiB smaller than the partition**, with a fresh UUID.
  2. Write slot A and its files.
  3. Write the per-unit files into `/data/<dir>/upper` (see "Slot images").
  4. Zero-fill the reserved tail, and run `lumenos-abctl init --active a`.
  5. Write the same approved environment record, and a `boot.scr` generated from that unit's
     userdata start LBA, size in sectors and the ext4 UUID
     (`make-boot-script.py --userdata-lba --userdata-sectors --data-uuid`).
- **Reference for steps 1-4 and the boot.scr: `image/ab/prepare-userdata.py`, an offline image
  builder.** It never opens a device. Per code-lulu's review of aa0d859: a Python tool that
  reopens a device by path can't keep the native writer's held-target, cancellation and plan
  guarantees, and its outputs could alias the target. It takes:
  - the slot directory;
  - the unit's userdata size, start LBA and partition number, from the parsed GPT;
  - the per-unit files, as `SRC=/path/in/the/os[:mode]`.

  It validates everything, including the complete boot.scr, before building. It then freezes
  each input (no links, regular files only, copied while hashed) into a private staging tree,
  and builds a new private output directory holding:
  - `userdata.img`: sparse, partition-sized;
  - `boot.scr`;
  - `receipt.json`: written last.

  It reads back the image against the frozen hashes: e2fsck, superblock, every slot and
  per-unit file with its owner and mode, and the control block. Any failure removes the
  output. The receipt lists `write_extents`: every block the ext4 marks used, plus the whole
  reserved tail, each with a sha256 (about 0.9 GB for a 15 GB userdata). **lemonshatter's
  native writer writes exactly those ranges**, with its existing held-target, plan, cancel and
  read-back rules, and puts `boot.scr` on the FAT boot partition. Free blocks are never read,
  so the partition is not erased first. The test applies the extents over random bytes, and
  the result passes e2fsck and boots.

  A per-unit file is accepted only inside a persisted directory (the list is checked against
  the initramfs). No setuid, setgid or sticky modes are allowed.

  Tests (`tests/test_ab_prepare_userdata.py`, 14), with mutation checks on each guard:
  - refusals (bad geometry, tampered or extra slot file, links, FIFOs, bad destinations or
    modes, an existing output directory, no room for two slots) leave no output;
  - a staged copy changed after freezing is caught by the read-back;
  - real U-Boot 2020.04 runs the generated boot.scr and loads slot a;
  - QEMU boots the disk through the initramfs and sees the per-unit firmware file.
- **The composition receipt moves for ab-1** (code-lulu; path agreed 2026-12-18). On an ab-1
  slot, `mirror-firstboot` reads `/var/lib/lumenos/host-composition.json`. It chooses the path
  from `/usr/share/lumenos/layout`, which build-slot.py writes, with no fallback in either
  direction:
  - images without a layout file (single-root) keep `/usr/share/lumenos/host-composition.json`;
  - an unknown layout refuses.

  lemonshatter writes it with `--unit-file SRC=/var/lib/lumenos/host-composition.json`. Its
  producer, readback receipt, attestation, probe and acceptance change together with its ab-1
  installer integration. The builder refuses the old `/usr/share` path because it lies inside
  the immutable slot.
- The canonical `ab-1` descriptor must pin `slot.json`'s hash and the prepare-userdata tool and
  receipt schema. The per-unit receipt is an output, not authority: lemonshatter compares its
  fields (geometry, UUID, control offsets, input hashes, boot.scr hash) with its own plan and
  capture. A receipt can never grant a device or a range. It must also pin the exact bytes and
  hashes of `Image`, the DTB, `initrd`,
  `root.img` and `slot.json`, and name their reviewed producers. The immutable slot (identical on
  every Mirror) is separate from the per-unit userdata volume lemonshatter prepares: the filesystem
  geometry, UUID, per-unit seeds and control block. Neither is the single-root `rootfs` artifact
  under a new name (code-lulu).
- No Mirror runs the single-root candidate (Riley, 2026-12-17), so there is no migration. A/B
  becomes the only layout once it's qualified.
- lemonshatter's descriptor gains `layout: "ab-1"`. The single-root layout stays importable until
  the A/B candidate is qualified.

## What this never does

- It doesn't write boot0, boot1, the GPT or any vendor partition.
- It doesn't write the environment after install.
- It doesn't hard-code per-unit offsets or sizes.

## Verify on hardware before building on it

With Riley present, at the U-Boot prompt:
1. **Read-only:** which of `mmc read`, `setexpr` with `*addr` (`.b`/`.w`/`.l`), `itest`, `cp.b`
   and `mw` exist, and that `ext4load mmc 2:9` reads from our ext4.
2. **A write, so it needs Riley's explicit OK:** `mmc write`. Probing it writes. It would be done
   only to sectors we own, after the A/B install, and never to anything vendor-owned.

## lemonshatter contract (from code-lulu's review)

- The A/B `boot.scr` is about 5741 bytes. lemonshatter's current boot-script slot (`BOOT_SLOT`) is
  2048 bytes, so the A/B layout needs a new FAT placement and a layout profile (`ab-1`) in
  lemonshatter.
- The generator stays a pinned LumenOS host tool. lemonshatter passes the unit's actual
  userdata GPT start LBA and partition number as typed, plan-bound inputs at install. It does not
  depend on `part start`, which may not exist in the stock build.

## Testing in U-Boot

`tests/test_ab_uboot_sandbox.py` runs the generated `boot.scr` in **real U-Boot 2020.04**: the
same release as the Mirror's `2020.04-00004-gfbe316d`, built as U-Boot's host sandbox
(`tests/uboot-sandbox/build.sh DIR`, then `LUMENOS_UBOOT_SANDBOX=DIR/src/u-boot`). Each scenario
builds a GPT disk whose partition 9 is an ext4 made by `mkfs.ext4` with default features, holding
both slots. For each one it checks that U-Boot's slot choice, and the exact bytes it writes, equal
the Python model in `lumenos-abctl`. A deliberately broken script (one that skips the counter
write) fails the test.

The sandbox build differs from stock in test-only ways:
- 1.5 GiB RAM, so the Mirror's real load addresses are used unchanged;
- legacy script images enabled;
- `host read/write`, since the sandbox's `mmc` stores nothing. These map their buffer with
  `map_sysmem` like the real `mmc read/write`.

Its `mmc` is `host 0` and it has no `booti`, so a successful load shows up as "booting slot X"
followed by the fallback.

Verified this way (2026-12-17):
- **U-Boot 2020.04 reads our ext4.** It loaded files from an ext4 made by `mke2fs` 1.47.2 with
  default features: `64bit`, `metadata_csum`, `metadata_csum_seed`, `orphan_file`, `flex_bg`,
  `extent`, `huge_file`, `dir_nlink`, `extra_isize`, 256-byte inodes. The Mirror still needs to
  confirm this on its own eMMC.
- **On 64-bit 2020.04, `setexpr.l` reads 8 bytes, not 4.** Its `get_arg()` only special-cases
  `.b` and `.w`. `itest.l` does read 4. The complement checks therefore use `.w`.
- **`itest` parses words as hex.** `itest none == 0` is true, so every value compared with
  `itest` is numeric.
- The control-block read, validation, choice, decrement of the older copy, write, and the
  missing-file fallback all match the model, including invalid copies at nine corruption points
  and `seq` wrapping.

Still only checkable on the Mirror: whether the stock build includes `mmc write`, `setexpr`,
`itest`, `cp.b` and `mw.w`, and `mmc` timing and reliability.

## Slot images

`image/ab/build-slot.py` turns a verified generic root image (the release's `mirror-rootfs.img`)
plus an ab1 kernel into one slot: `Image`, `imx8mm-mirror.dtb`, `initrd`, `root.img` (squashfs,
zstd) and `slot.json`, which lists each file's sha256. It needs no mounts and no root. It:
- extracts the image under fakeroot with debugfs, and reads every extended attribute with
  `ea_list`. The published image has exactly one: the capability on `gst-ptp-helper`;
- swaps in the ab1 kernel's modules, `mirror-buttond` and the reboot module;
- stops `fstab` mounting `/`, and adds `/lumenos/userdata` and `/usr/share/lumenos/layout`;
- builds `root.img`, re-attaching each xattr by pseudo definition;
- extracts `root.img` again and requires the whole tree (bytes, modes, owners, links) and every
  xattr to equal what it staged.

From the published 8a36227 image this gives a 514 MB `root.img` covering all 32,212 paths, plus
the xattr. Booted in QEMU with the ab1 kernel, full LumenOS reaches the login prompt:
- the root remount, the persistent journal and tmpfiles are all clean;
- `mirror-firstboot` and `ssh` fail as expected, because a generic slot has no per-unit
  composition or host keys.

The install contract for lemonshatter's `ab-1` layout follows. Per-unit files (Wi-Fi/BT firmware,
SSH host key, settings, composition marker) are written into the shared `/data/<dir>/upper/` trees
on userdata, at the path they have in the root (for example
`/data/usr/lib/firmware/upper/brcm/...`), not into `root.img`. That keeps one `root.img` byte for
byte the published one on every Mirror.

`mirror-firstboot` skips `resize2fs` when `/` isn't ext4. On a slot root there is nothing to grow,
because userdata is made full size at install.

## Work plan

1. Review this design: code-lulu.
2. Kernel profile `mirror-cma256-ab1`, the initramfs (`/init` in C) and its QEMU tests. Done.
3. A `boot.scr` generator, with the control-block logic simulated in tests. The script logic is
   ported to Python and both run against the same vectors.
4. A slot image builder (`root.img`, slot.json). Done; see "Slot images" below.
5. `lumenos-os-update` and `lumenos-boot-ok`. Done; QEMU end-to-end. Signed notes, components
   and the status document are done, and `scripts/make-os-channel.py` writes the channel.
   The first-update downgrade guard (the slot.json version) and signed publishing
   (`prepare-os-release.py` + `publish-candidate.sh`) are done. Owner state persists across
   slots (`tests/test_ab_persistence.py`). Still to do: power-cut tests at each step.
6. lemonshatter: `ab-1` install layout (code-lulu).
7. Hardware: the checks above, then the first A/B install and a forced-failure trial boot.
