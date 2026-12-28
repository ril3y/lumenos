# LumenOS

**LumenOS** is a Debian-based operating system for the lululemon Mirror v1.1 (NXP i.MX8M Mini).
It turns the Mirror into a calm, always-on smart mirror you control: a clock, weather and tides face,
an owner settings site on your network, an API for your own apps and AI agents, voice wake, and
signed over-the-air updates that roll back by themselves if something goes wrong.

<img src="docs/images/face-idle.png" alt="The LumenOS idle face on the Mirror" width="300" align="right">

- **A face built for a mirror.** Time, weather, forecast and tides are arranged around the edges and
  the middle of the glass stays dark, so it still works as a mirror. The picture is a real screenshot
  from a running Mirror ([how to take your own](docs/screenshots.md)).
- **Installed from your desktop.** [lemonshatter](https://github.com/ril3y/lemonshatter) backs up the
  Mirror, extracts the hardware-specific firmware and settings from *your* unit, and installs LumenOS
  over USB. No serial cable is needed, and a verified backup is taken before anything is written.
- **Updates over Wi-Fi, safely.** The system lives in two slots (A/B). An update installs into the
  unused slot and the Mirror restarts into it on trial. If the new system isn't healthy, the Mirror
  goes back to the previous one by itself. Updates are signed and every byte is checked
  ([A/B updates](docs/lumenos-ab-updates.md), [release trust](docs/release-trust.md)).
- **Settings in your browser.** An HTTPS owner site on your local network covers the layout, apps,
  pages, schedules, motion and privacy (camera and microphone are off until you allow them), services
  and updates.
- **An API for apps and agents.** Show cards, toasts, images and video on the glass from your own code
  or an AI agent, with per-key permissions ([agent API](docs/mirror-agent-api-v1.md),
  [voice and agents](docs/voice-and-agent-api.md)).
- **All the hardware working.** It runs a source-built mainline Linux 6.18 kernel, with GPU-composited
  graphics (etnaviv), hardware video decode, stereo speakers, microphone, camera, Wi-Fi and Bluetooth.

<br clear="right">

> For hardware you own. Installing LumenOS replaces the stock firmware and voids the warranty.
> lemonshatter takes a full verified backup first, so you can always restore the original system.

## Get started

1. Install [lemonshatter](https://github.com/ril3y/lemonshatter) on a Linux desktop.
2. Follow its wizard. It backs up the Mirror (or uses a backup you already made), checks a signed
   LumenOS release, builds the image for your unit, writes it and checks the result.
3. When the Mirror boots, it shows the address of its settings site. Open it in a browser on the same
   network.

After that, updates arrive over Wi-Fi. Releases are on
[this repository's releases page](https://github.com/ril3y/lumenos/releases).

## Hardware status

| Hardware | Status | Notes |
|---|---|---|
| Display (DSI→LVDS, 1920×1080, portrait) | ✅ | [display](docs/drivers/D3-display.md) |
| Backlight | ✅ | PWM 0–100; off when the face sleeps |
| GPU (Vivante GC600 / GC520) | ✅ | GC600 composites the screen (etnaviv); GC520 video path |
| Hardware video decode (Hantro G1/G2) | ✅ | H.264 and HEVC |
| Speakers (2× TAS5806) | ✅ | the DSP tables come from your own backup ([speakers](docs/drivers/D4-speakers.md)) |
| Microphone | ✅ | used for voice wake; off until allowed ([mic](docs/drivers/D5-mic.md)) |
| Camera (OV5640) | ✅ | shared camera hub; off until allowed ([camera](docs/drivers/D10-camera.md)) |
| Wi-Fi (BCM4345/6) | ✅ | [Wi-Fi](docs/drivers/D6-wifi.md) |
| Bluetooth (BCM4345C0) | ✅ | scans and pairs; no audio profiles yet |
| Bottom button | ✅ | tap / double / hold events |
| Touch | n/a | the Mirror has no touch panel |

[docs/STATUS.md](docs/STATUS.md) has the full table with notes on how each block was verified.

## Documentation

**Using and updating**
- [A/B updates](docs/lumenos-ab-updates.md) and [the update system](docs/lumenos-updates.md)
- [Release trust](docs/release-trust.md): what is signed, how to verify a release, and how a fork
  uses its own key
- [Screenshots](docs/screenshots.md)

**Building on it**
- [Agent API](docs/mirror-agent-api-v1.md) and [voice and agents](docs/voice-and-agent-api.md)
- [Developer guide](docs/developer-guide.md): audio, camera, display and UI on the Mirror
- [Tools for your own Mirror](docs/tools.md): partition, amp DSP and firmware extraction from your own backup

**Building LumenOS**
- [Source kernel build](docs/source-kernel-build.md) and [system build and CI](docs/system-build-ci.md)
- [Building the LumenOS image](docs/lumenos-build.md) and [partition-level install](docs/lumenos-install.md)

**How the hardware was brought up**
- [Reverse-engineering method](docs/00-reverse-engineering.md), [boot chain](docs/boot-chain-anatomy.md),
  [hardware reference](docs/hardware-reference.md)
- Manual bring-up steps: [U-Boot and backup](docs/01-get-uboot.md), [kernel](docs/02-build-kernel.md),
  [rootfs](docs/03-build-rootfs.md), [flash](docs/04-flash-and-persist.md),
  [vendor blobs](docs/05-extract-vendor-blobs.md)

## Hardware summary

| | |
|---|---|
| SoC | NXP i.MX8M Mini, 4× Cortex-A53 |
| RAM / storage | 2 GiB LPDDR4 / 16 GiB eMMC |
| Display | 1920×1080 LVDS panel via TI SN65DSI83, mounted portrait |
| Audio | 2× TI TAS5806 amps (stereo), I²S microphone |
| Camera | OmniVision OV5640, MIPI CSI-2 |
| Wireless | BCM4345/6 Wi-Fi and Bluetooth |
| Input | one bottom button; no touch screen |

## Credits and license

LumenOS builds on the work of others. **[gouda-percha](https://failedattempts.neocities.org/)**
found bootloader and root access on the locked Mirror. The original Debian and mainline-kernel port,
whose device tree, kernel patches and hardware bring-up the LumenOS kernel is built on, is
**[LemonadeMirror](https://github.com/ikiiftekhar2/lemonademirror) by ikiiftekhar2**. The full
lineage is in [CREDITS.md](CREDITS.md).

Kernel patches and the device tree are GPL-2.0-only; everything else is MIT unless noted
([LICENSE](LICENSE)). LumenOS is not affiliated with or endorsed by lululemon or NXP. "Mirror" and
"lululemon" are trademarks of their owners, used here only to describe the hardware.
