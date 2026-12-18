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

### 3. The boot counter is a raw control block in sectors 0–1 of `userdata`

- ext4 never uses the first 1024 bytes of its partition (the superblock starts at 1024). We put two
  512-byte copies of a control block there, each with a sequence number. The copy that is valid and
  has the higher sequence number wins.
- Fields: magic `LMAB`, version, `active` (a/b), `trial` (none/a/b), `tries_left` and `seq`. Each
  copy ends with the bitwise complement of its 12-byte header and a second magic. A CRC was
  rejected because whether `crc32`'s destination is an address or a variable depends on
  `CONFIG_CRC32_VERIFY` (verified in the 2020.04 source, `cmd/mem.c`), which we can't see in the
  stock build. The complement needs only `setexpr` XOR and `itest`. Implemented:
  `services/lumenos-ab/lumenos-abctl` and `image/ab/make-boot-script.py`.
- `boot.scr` does this:
  1. `mmc read` both copies and validate them (both magics, the complement, field rules).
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
- Linux does every read-compute-write-read-back inside one `Transaction`: one fd under an exclusive
  `flock`. Before writing, it re-reads and refuses if the block changed since the decision. The
  updater, `lumenos-boot-ok` and status all go through it.
- `mkfs` zeroes the first 1024 bytes (code-lulu, verified). The installer must therefore run
  `lumenos-abctl init` **after** the final `mkfs` of `userdata`, and lemonshatter's attestation of
  the userdata prefix must include these sectors.
- **Assumption, unproven until hardware:** that a power cut during one 512-byte write can't damage
  the adjacent sector.
- **To verify on hardware:** that `mmc read`/`mmc write`, `setexpr.b`/`setexpr.l` with `*addr`
  memory reads, and `crc32 … *addr` work in this U-Boot. If `mmc write` isn't available, the fallback
  is `ext4write` into a counter file, which is weaker because U-Boot does not replay the ext4
  journal.

### 4. Initramfs

The initramfs is one static C program, `/init` (`image/ab/initramfs/init.c`), with no shell and no
modules. `image/ab/build-initramfs.py` packs it reproducibly (same bytes every build). `/init`:
- reads `lumenos.slot=a|b` (required) and `lumenos.datalabel=` (default `userdata`) from the kernel
  command line;
- waits up to 10 s for exactly one partition with that GPT name, and mounts it (ext4);
- loop-mounts `/slots/<x>/root.img` read-only. It's erofs or squashfs; `/init` takes whichever the
  kernel recognises;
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
- that a missing slot argument or a missing data partition fails and reboots.

First-boot configuration, the per-unit firmware and the UI and GPU layers (layers 1–2) all live in
`/data`, so a new slot keeps them.

### 5. Updater: one more component in `lumenos-update`

The UI updater's trust model is reused unchanged: an ed25519-signed channel file, a manifest pinned
by sha256, https only, no downgrades, a list of bad versions and a lock. The steps:

1. Fetch `image-stable.json` from `ril3y/lumenos` and check its signature and its `platform` field.
2. Stream every artifact into `/slots/<inactive>/.staging`, checking each hash as it downloads, then
   fsync and rename. Free space is checked before anything is written.
3. Write the control block with `trial=<inactive>` and `tries_left=3`.
4. Reboot inside `INSTALL_HOURS`, or immediately with `apply --now`.
5. After boot, `lumenos-boot-ok.service` runs. Once Weston, `lumenos-web`, networking and sshd are
   healthy, it sets `active=<trial>` and `trial=none`. If they aren't healthy, it reboots, which uses
   up the remaining tries.
6. A failed trial is recorded in `bad_versions` and its slot is reused for the next attempt.

**RAUC is not used.** Its slots are block devices, and its U-Boot backend relies on the environment.
With file slots, a single-copy environment and a signed channel we already run, it would add a
dependency without adding safety.

### 6. Install and migration (lemonshatter)

- A clean install creates the ext4 `LUMENOS` filesystem on `userdata` and writes slot A plus the
  control block (`active=a`). It writes the per-unit firmware into `/data/firmware`, then writes the
  same approved environment record and a new `boot.scr`.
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
5. The `lumenos-update` image component, `lumenos-boot-ok`, and failure-path tests (power cut at
   each step).
6. lemonshatter: `ab-1` install layout (code-lulu).
7. Hardware: the checks above, then the first A/B install and a forced-failure trial boot.
