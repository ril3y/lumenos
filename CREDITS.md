# Credits & lineage

**LumenOS** stands on the shoulders of the people who did the hard original work. It is a
derivative project, and the lineage below is deliberate and permanent — please keep it intact in
any further fork.

## The chain of work this builds on

1. **Locked-unit access — [gouda-percha](https://failedattempts.neocities.org/)** (Discord: `gouda-percha`)
   Cracked bootloader/root access on the locked Lululemon Mirror (HAB secure boot is enabled; you
   cannot flash your own bootloader). None of the rest is reachable without this. Start there:
   **https://failedattempts.neocities.org/**

2. **The Linux port — [lemonademirror](https://github.com/ikiiftekhar2/lemonademirror) by ikiiftekhar2**
   The original Debian + mainline-kernel port of the Mirror: the device tree, kernel patches, and the
   full D1–D10 hardware bring-up (display + 90° rotation, backlight, dual TAS5806 speakers, SAI mic,
   BCM4345 WiFi/BT, bottom button, OV5640 camera), plus the reuse-the-GPT flash method (kernel/dtb/
   `boot.scr` in the `boot_b` FAT partition, rootfs on `userdata`, persist via a one-time `saveenv`).
   LumenOS is a fork of this repo; it remains the `upstream` remote.

## What LumenOS / this project adds

Real engineering layered on top of the above — not a re-skin:

- **[lemonshatter](https://github.com/ril3y/lemonshatter)** — a cross-platform installer & recovery
  GUI with a **native Rust implementation of the i.MX8MM SDP protocol**, replacing NXP `uuu`. It
  RAM-boots the board over USB (no serial/UART cable required), so backup/install/restore work from
  a normal desktop.
- **A mandatory, verified, read-only backup** of all three eMMC areas (user + boot0 + boot1,
  including the CAAM-wrapped RPMB key blob in boot1) before anything destructive is allowed.
- **A writable-UMS restore path** to return a unit to bone-stock (new ground: upstream documents but
  did not test full restore).
- **A/B dual-slot, un-brickable updates (RAUC)** and the LumenOS appliance divergence.

## Third-party media

- **Chime sound** (`services/lumenos-media/assets/chime.wav`) — "complete" from the
  [freedesktop sound theme](https://www.freedesktop.org/wiki/Specifications/sound-theme-spec/)
  (`sound-theme-freedesktop` 0.8), by Dr. Richard Boulanger et al, licensed
  [CC-BY-3.0](https://creativecommons.org/licenses/by/3.0/). Converted to 48 kHz stereo WAV.
  License text and provenance: `licenses/sound-theme-freedesktop-0.8/`, `assets/manifest.json`.
- The demo video is LumenOS's own generated test pattern (CC0-1.0).

## Not affiliated

Not affiliated with, or endorsed by, lululemon or NXP. "Mirror" and "lululemon" are trademarks of
their respective owners, used here only to describe the hardware this project runs on.

## Licensing (summary — see `LICENSE` and `NOTICE`)

- Kernel patches under `kernel/patches/` and the device tree are **GPL-2.0-only** (derivatives of the
  Linux kernel). If LumenOS images are distributed, the corresponding source is offered per GPL-2.0.
- Other docs/scripts inherited from lemonademirror are **MIT**; their copyright and permission
  notices are preserved in `LICENSE`.
- New LumenOS/lemonshatter code is added under the project's stated license without removing or
  altering any upstream notice.
