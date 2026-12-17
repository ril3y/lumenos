# 5. Extract the vendor firmware blobs from your backup

Two drivers need binary firmware that originates from the stock image and is **not redistributed in
this repo**. You extract them from the eMMC backup you took in [step 1](01-get-uboot.md), so every
blob is from your own device.

| Blob | For | Source in the stock image |
|---|---|---|
| `tas5805m_dsp_tweeters.bin`, `tas5805m_dsp_woofers.bin` | speakers (D4) | the two amp DSP register tables, compiled into the **vendor Android kernel** (`boot_a`) |
| `brcmfmac43455-sdio.bin`, `.txt` (NVRAM), `.clm_blob` | WiFi (D6) | the **vendor partition** firmware directory |
| `BCM4345C0.hcd` | Bluetooth (D7) | same |

## WiFi / BT firmware
These are ordinary files in the vendor filesystem. Loop-mount or extract the vendor partition from
your backup and copy them:
```sh
# from vendor_a.img (ext4) or the mounted vendor partition:
find . -iname 'brcmfmac43455-sdio*' -o -iname 'BCM4345*.hcd'
cp brcmfmac43455-sdio.bin brcmfmac43455-sdio.txt brcmfmac43455-sdio.clm_blob BCM4345C0.hcd \
   <rootfs>/lib/firmware/brcm/
```
The `.txt` is the board NVRAM; `brcmfmac` loads it automatically next to the `.bin`.

## Amp DSP tables (from the vendor kernel)
The amp "DSP program" is two `{reg,val}` tables compiled into the vendor kernel in `boot_a`, as
`registers_tweeters` and `registers_woofers`. They are **per-unit tuning**, and their length differs
between kernel builds: 3262 bytes on some, 3264 on others. Use the generic extractor, which decodes
the vendor's own amp-init code. It learns each table's length and which amp it belongs to (`0x2c`
tweeters, `0x2f` woofers), and needs no hand-built `vmlinux` and no hash list:
```sh
scripts/extract-partition.py mmcblk2.img boot_a boot_a.img
scripts/amp/extract-amp-profile.py --boot-a boot_a.img \
    --profile profiles/mirror-v1.1-tas5806.json --out-dir ./amp-out --capture-id my-mirror
cp amp-out/current/tas5805m_dsp_*.bin <rootfs>/lib/firmware/
```
Details, and the install helper for a flashed card, are in [tools.md](tools.md#2-speaker-amp-dsp-tables-scriptsampextract-amp-profilepy).
The older `extract-vendor-blobs.sh` was removed: it assumed 3264-byte tables (it fails on
3262-byte units) and needed a hand-reconstructed `vmlinux`.

## Why they're not in the repo
These blobs are vendor/NXP/Broadcom-derived; redistributing them is a licensing grey area. Extracting
them from the firmware already on hardware you own is clean. The repo ships everything *around* them —
drivers, device tree, the extraction tooling — so the only vendor bytes on your mirror are ones that
were already there.

Once the blobs are in place, (re)build or update your rootfs and flash
([step 4](04-flash-and-persist.md)). Then see the [developer guide](developer-guide.md) to build on
top.
