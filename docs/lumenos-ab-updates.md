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
  /slots/a/{Image, imx8mm-mirror.dtb, initrd, root.erofs, slot.json}
  /slots/b/{...}
  /data/{etc-upper, var, home, opt-lumenos, firmware}   writable, per-unit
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
  5. If ext4load fails for the chosen slot, try the other slot in the same boot.
- Linux (`lumenos-update`) writes the block with `O_DIRECT` and `fsync`, alternating copies.
- **To verify on hardware:** that `mmc read`/`mmc write`, `setexpr.b`/`setexpr.l` with `*addr`
  memory reads, and `crc32 … *addr` work in this U-Boot. If `mmc write` isn't available, the fallback
  is `ext4write` into a counter file, which is weaker because U-Boot does not replay the ext4
  journal.

### 4. Initramfs

A small initramfs, built in our image pipeline from busybox plus our script:
- mounts `userdata`;
- loop-mounts `/slots/<x>/root.erofs` read-only (the slot comes from `lumenos.slot=` on the kernel
  command line);
- mounts the overlay for `/etc` with its upper directory in `/data/etc-upper`;
- binds `/var`, `/home` and `/opt/lumenos` from `/data`;
- runs `switch_root`.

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

These are read-only checks at the U-Boot prompt or on a RAM-booted helper, run with Riley present:
1. Which of `mmc read`, `mmc write`, `setexpr` with `*addr`, `crc32` and `unzip` exist.
2. That `ext4load mmc 2:9` reads a file from an ext4 made by our `mkfs` (on a test card, or on
   userdata only with Riley's OK).

## Work plan

1. Review this design: code-lulu.
2. Kernel profile with `EROFS_FS=y` and `OVERLAY_FS=y`, plus the initramfs builder and its tests.
3. A `boot.scr` generator, with the control-block logic simulated in tests. The script logic is
   ported to Python and both run against the same vectors.
4. A slot image builder (erofs root, slot.json) as an output of the image pipeline.
5. The `lumenos-update` image component, `lumenos-boot-ok`, and failure-path tests (power cut at
   each step).
6. lemonshatter: `ab-1` install layout (code-lulu).
7. Hardware: the checks above, then the first A/B install and a forced-failure trial boot.
