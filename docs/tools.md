# Tools for your own Mirror

These scripts are in this repository, and anyone with a lululemon Mirror v1.1 (NXP i.MX8MM) can use
them. All of them work **offline on a backup file**. They never touch a device unless a tool says so
and you pass its explicit write flag. Nothing here contains per-unit data: each unit's firmware and
DSP tuning is extracted from **that unit's own backup**, because units differ.

Each tool's `--help` gives the full options. Run them with Python 3 on Linux. No root is
needed, except where noted.

| Task | Tool |
|---|---|
| List a backup's partitions, or copy one out | `scripts/extract-partition.py` |
| Extract the speaker amp DSP tables (both known firmware variants) | `scripts/amp/extract-amp-profile.py` |
| Put those tables onto a flashed SD card / eMMC root | `scripts/amp/install-amp-firmware.py` |
| Wi-Fi / Bluetooth firmware | automatic at first boot (`mirror-firstboot`) |
| Back up, restore or install a Mirror over USB, without serial | [lemonshatter](https://github.com/ril3y/lemonshatter) |
| Save hand-made files off a running Mirror before wiping it | `scripts/mirror-snapshot.sh` |
| Build or check a LumenOS image | `image/derive-from-parent.py`, `image/check-image-profile.py` |

## 1. Get a partition out of a whole-eMMC backup: `scripts/extract-partition.py`

```sh
scripts/extract-partition.py mmcblk2.img --list            # print the GPT
scripts/extract-partition.py mmcblk2.img boot_a boot_a.img # copy one partition by name
```

It reads the backup's own GPT, checking the header and entry CRCs, so no offsets are assumed. It
refuses a partition that runs past the end of a truncated capture, and it never overwrites an
existing file. The stock layout has 12 partitions: `dtbo_a/b`, `boot_a/b`, `misc`, `metadata`,
`presistdata`, `super`, `userdata`, `fbmisc` and `vbmeta_a/b`.

## 2. Speaker amp DSP tables: `scripts/amp/extract-amp-profile.py`

The Mirror has two TI TAS5806 amps: `0x2c` drives the tweeters and `0x2f` the woofers. Each needs a
DSP register program, and that program is the speakers' **active crossover**: it keeps bass out of
the tweeters. The programs are compiled into the vendor Android kernel in `boot_a` and are tuned per
unit, so they must come from your own backup. Never copy them from another unit, and never skip them.

```sh
scripts/extract-partition.py mmcblk2.img boot_a boot_a.img
scripts/amp/extract-amp-profile.py --boot-a boot_a.img \
    --profile profiles/mirror-v1.1-tas5806.json --out-dir ./amp-out --capture-id my-mirror
ls amp-out/current/   # tas5805m_dsp_tweeters.bin  tas5805m_dsp_woofers.bin  amp-manifest.json
```

How it works:
- It unpacks the kernel, rebuilds the symbol table from its kallsyms, and decodes the vendor's AArch64
  amp-init routine.
- From that code it learns the table length, the stride, and **which table goes to which amp** (the
  routine compares the I²C client against `0x2f`). It does not use a list of known hashes.
- So it works on units with different tuning and on both known kernel variants:

| Kernel variant | Table length | Status |
|---|---|---|
| The `cmp …,#0xcbe` builds | 3262 bytes | extracted |
| The `cmp …,#0xcc0` builds | 3264 bytes | extracted |

  Both were checked against real backups.
- An unknown variant is refused with an explicit "audio unavailable" result. Nothing is guessed.
- `amp-manifest.json` records each table's source offset, hash, role and amp address, plus the
  tool, profile and decoder hashes.
- The output directory must not exist yet. Each run publishes one complete generation, and
  `current` points to it.
- `--self-test` runs the tool against the bundled fixture.

The older hash list and some device-tree comments label the tweeter and woofer tables the other way
round. That labelling is wrong. Trust this tool's role assignment, which comes from the vendor code.

The firmware files go in `/lib/firmware/`. The mainline `snd_soc_tas5805m` driver loads them through
the device tree's `ti,dsp-config-name`.

## 3. Install the amp tables onto a flashed card: `scripts/amp/install-amp-firmware.py`

```sh
sudo scripts/amp/install-amp-firmware.py /dev/sdX            # dry run: extract and verify only
sudo scripts/amp/install-amp-firmware.py /dev/sdX --write    # write them into MIRRORROOT
```

Without `--write` it never modifies anything. With `--write`, if it fails after the writable mount,
it reports the result as INCOMPLETE. See `--help` and [image-provisioning.md](image-provisioning.md).

## 4. Wi-Fi and Bluetooth firmware: automatic

On first boot, LumenOS's `mirror-firstboot` finds `vendor_a` inside the stock `super` partition, by
reading its logical-partition metadata. It mounts that read-only and installs the Broadcom
BCM4345/6 firmware, NVRAM and CLM blob. Bluetooth firmware is optional. Network and SSH setup come
first, and a missing or unusual audio or Bluetooth blob cannot stop them. For a manual install, see
[05-extract-vendor-blobs.md](05-extract-vendor-blobs.md).

## 5. Backup, restore and install: lemonshatter

[lemonshatter](https://github.com/ril3y/lemonshatter) RAM-boots the Mirror over USB, using its own
Rust implementation of NXP's SDP protocol, so no serial cable is needed. It takes a verified,
read-only backup of all three eMMC areas before it allows anything destructive. It installs LumenOS
releases from this repository's [releases page](https://github.com/ril3y/lumenos/releases).

## Notes

- Backups of a Mirror contain that unit's secrets: the RPMB key blob in boot1, Wi-Fi credentials and
  device keys. Keep them private. Don't share them or other people's images.
- These tools are tested offline (`python3 -m unittest discover -s tests`). Audio on hardware is
  validated on one unit so far. Reports from other units are welcome.
