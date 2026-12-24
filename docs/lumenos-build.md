# Building the LumenOS image

How the flashable **LumenOS** image artifacts are produced, what they contain, and how they
feed the installer. For lineage and licensing see [`../CREDITS.md`](../CREDITS.md) and
[`../NOTICE`](../NOTICE); LumenOS is our fork of **lemonademirror** (itself derived from
**gouda-percha**), a Debian trixie arm64 + mainline 6.18 appliance for the Lululemon Mirror
(NXP i.MX8M Mini, board "v1.1 EVT rev A08").

> Current source recipe (2026-12-07): builds the kernel/DTB/modules, managed
> Weston/Cog rootfs and generic install bundle from source inputs. The new GC520
> 0.1.0 component is installed inert and remains unqualified. The older path A/B
> notes and December 4 hashes below are historical, not current build commands.

## Current source-built entrypoint

Prepare the hash-locked Debian SDK as data, outside the build work directory:

```sh
python3 -I scripts/prepare-gc520-sdk.py --download \
  --cache /path/to/sdk-deb-cache --directory /path/to/new-sdk
bash scripts/build-in-container.sh image --profile mirror-cma256 \
  --gc520-sdk /path/to/new-sdk
```

Omit `--download` when all pinned `.deb` files are already cached. Preparation
executes no maintainer scripts or target programs. The container wrapper maps the
SDK read-only to `/inputs/gc520-sdk`; the builder rechecks its complete file map
before the kernel build. The image workflow explicitly performs this preparation
after its native ARM64/disk preflight. It is not dispatched by this integration.
For a qualified local Debian build host, the equivalent root build is:

```sh
sudo env LUMENOS_GC520_SDK=/path/to/new-sdk \
  bash scripts/build-system.sh --mode image --profile mirror-cma256 \
  --work /path/to/new-system-work
```

SDK input is required for image/reproducibility mode; kernel/checks mode does not
require it. `--mode reproducibility` builds twice and retains the actual comparison
result. The previous `5cb3587` byte-identity evidence does not qualify this changed
image recipe or establish cross-host/container reproducibility.

The builder cross-compiles `/opt/lumenos/gc520/0.1.0` from reviewed source, installs
only its versioned runtime/header/license files, validates required runtime
packages and audits actual staged dependency/version providers before mkfs.
`gc520-component.json`, `gc520-static-dependencies.json`, `image-gc520-packages.json`
and the separate source-only `gc520-tests-0.1.0.tar.xz` are release artifacts;
the tests/media/oracles are not installed in the rootfs. Static ABI checks do not
prove full symbol relocation, plugin behavior or GPU playback.

There is no GC520 unit, autoplay, authorization marker or session receipt in the
generic image. GC600/Weston kiosk defaults remain in force; `hardware_qualified`
is false. The new product binaries, source-built CMA256 kernel and managed image
need separate user-watched qualification. Publication remains subject to the
[provenance gate](lumenos-gc520-provenance-audit.md). This does not replace the
already-published `5cb3587` generic preview or change lemonshatter's pinned asset.

One complete host build of this integration passed on December 7, using frozen
source `64c8c55` plus the eight-file integration patch. All 174 release checksum
entries passed. The 1,473 kernel distribution files matched the earlier CMA256
build byte for byte; the three newly compiled GC520 runtime ELFs matched the
reviewed component. The final-root static dependency audit checked 31 objects.
Host validation passed 192 tests plus 4,144 normal and 4,144 sanitizer assertions.
This is one complete image build, not a two-build image reproducibility result.

Lemonshatter also composed this generic image using synthetic recovery/Wi-Fi
inputs and a private stock `boot_a` snapshot: all seven firmware files passed
readback, the original capture remained unchanged, and all three GC520 runtime
ELFs survived rootfs personalization unchanged. These fixture images must never
be flashed. No hardware or product runtime qualification follows from this test.
Offline evidence is under
`/fast-pool/home-ril3y/agent-mail/gc520-image-integration-20261207/`;
the candidate release manifest is
`c4066ce174dd4b4e45205c76f649734bc5f4c5db8fc21e246fd60c403dbc6afe`.

## Release candidate from a fresh build (with the A/B slot set)

From a **full clone** (not a `git worktree`: the container mounts only the checkout, and
`scripts/source-identity.py` refuses a gitdir outside it before docker starts) with a
clean tree:

```sh
LUMENOS_IMAGE_FLAVOR=release bash scripts/build-in-container.sh image \
  --gc520-sdk /path/to/sdk --control-dist /path/to/control-helper \
  --work /workspace/build/out/system [--tag lumenos-candidate-YYYYMMDD]
python3 -I image/make-candidate.py --build build/out/system --out build/out/candidate \
  --source-commit "$(git rev-parse HEAD)"
```

`build-system.sh --mode image` builds the `mirror-cma256` kernel, the image, then the
slot step (also `--mode slot` on its own): the `mirror-cma256-ab1` kernel
(`--ab-profile`) into `WORK/ab-kernel` and `image/ab/build-release-slot.py`, which runs
`image/ab/build-slot.py` on the image's own `mirror-rootfs.img.xz` and writes
`WORK/ab-slot/` plus `WORK/ab-slot-build.json`, and LAST the installer bundle
(`WORK/dist`, `package-system.py --ab-slot --ab-slot-receipt`), which carries the slot as
`image/ab-slot/{slot.json,Image,imx8mm-mirror.dtb,initrd,root.img}` and
`image/ab-slot-build.json`, listed in `release-manifest.json` like every other member.
`--mode slot` on an existing image build refuses while an older `WORK/dist` (without the
slot) exists; remove it and the mode re-makes it.
`--tag` (or `LUMENOS_RELEASE_TAG`) names the slot; default `lumenos-<commit 12 hex>`.
`LUMENOS_IMAGE_FLAVOR=debug` keeps the six DEBUG-only overlay files and allows a
modified checkout (recorded as `tree_clean: false`); make-candidate refuses it.

Source identity: `build-components.json` gains
`"source": {"commit": "<40 hex>", "tree_clean": true}`, from `git rev-parse HEAD` at
build start; the overlay is copied from that commit's blobs and HEAD is re-checked
before receipts are written.

Candidate output (`make-candidate.py --out OUT`):

| file | what |
|---|---|
| `lumenos-mirror-TAG.tar`, `.release.json` | installer archive (package-download); holds the A/B slot set under `image/` |
| `candidate-descriptor.json` | unchanged fresh-build shape (below) |
| `ab-slot-descriptor.json` | informational slot summary for channel tooling; not a pin |
| `ab-slot/` | flat copies of the archived `slot.json`, `Image`, `imx8mm-mirror.dtb`, `initrd`, `root.img` |

Inside the archive (each pinned by `release-manifest.json`, itself pinned by the
descriptor's `release_manifest_sha256` and the archive sha256):

```
image/ab-slot/slot.json  image/ab-slot/Image  image/ab-slot/imx8mm-mirror.dtb
image/ab-slot/initrd     image/ab-slot/root.img
image/ab-slot-build.json
```

The installer therefore authenticates the slot set and its build receipt with the pins it
already compiles in for the archive: no second pin, no separate download. A bundle without
the slot (`--without-slot`) has none of these members; make-candidate refuses a bundle whose
slot members are missing, extra, or differ by one byte from the slot it checked.

`candidate-descriptor.json` is exactly the agreed shape lemonshatter parses with
`deny_unknown_fields`: keys `schema, kind ("lumenos-generic-image-candidate"), github
{repository, tag, asset, published}, archive {bytes, sha256}, release_manifest_sha256,
rootfs {bytes, sha256, xz_bytes, xz_sha256}, boot {bytes, sha256}, kernel_release,
source_commit, parent_rootfs_sha256 (null), receipts (exactly build-components,
artifact-manifest, rootfs-layout, ui-component, web-component), hardware_qualified,
scope`. No key was added. Its archive pin is bound to the archive's real contents:
make-candidate re-hashes every tar member and requires `image/` and `kernel/` to equal
the build's `image/dist` (plus the slot set) and `kernel/dist`, so a mixed or stale
`dist/` is refused.

`rootfs` is bound to the bytes: `rootfs-layout.json` must be `image/rootfs-receipt.py`'s
shape (schema 1, `ext4`, `block_bytes` 1 KiB..64 KiB, `bytes` a whole number of blocks,
at most 8 GiB, 64-hex `sha256`), and `mirror-rootfs.img.xz` must stream-expand to exactly
`bytes` (refused the moment it runs past), with an ext4 superblock of that geometry and
that sha256.

`ab-slot-descriptor.json` (informational; the archive is the authority):

```json
{
  "schema": 1, "kind": "lumenos-ab-slot-candidate", "layout": "ab-1",
  "authority": "informational: ... authenticated by its release-manifest.json; this file is not a pin",
  "candidate": {"repository": "ril3y/lumenos", "tag": "TAG", "asset": "lumenos-mirror-TAG.tar",
                "archive_sha256": "...", "release_manifest_sha256": "...",
                "rootfs_sha256": "<= candidate rootfs.sha256>", "source_commit": "<40 hex>"},
  "archive_members": {"image/ab-slot/slot.json": {"bytes": 0, "sha256": "..."}, "...": {},
                      "image/ab-slot-build.json": {}},
  "slot": {"tag": "TAG", "kernel_release": "...-ab1", "kernel_profile": "mirror-cma256-ab1",
           "source_rootfs_sha256": "<= candidate rootfs.sha256>",
           "slot_json": {"bytes": 0, "sha256": "..."},
           "files": {"Image": {"bytes": 0, "sha256": "..."}, "imx8mm-mirror.dtb": {},
                     "initrd": {}, "root.img": {}}},
  "receipt": {"name": "image/ab-slot-build.json", "bytes": 0, "sha256": "..."},
  "layout_admitted": ["slot.json is schema 1, layout ab-1, ...", "..."],
  "hardware_qualified": false,
  "scope": "A/B slot (layout ab-1) built from the candidate rootfs; admitted by the offline layout checks above only; never booted on a Mirror: hardware_qualified false"
}
```

`layout_admitted` lists what make-candidate checked offline (slot shape, file hashes, root
from this rootfs, ab1 kernel, receipt identity). None of it is hardware qualification:
`hardware_qualified` stays `false` in both descriptors until a Mirror boots the slot.
`make-os-channel.py --candidate OUT --archive-sha256 H` builds the OS update channel,
authenticating each flat `ab-slot/` file against the archived manifest (the archive pin
survives `published` flipping in the candidate descriptor).

The generic boot image reserves **8192** bytes for `boot.scr` (was 2048) so the A/B
script fits; `check-image-profile.py boot` checks it. lemonshatter's release branch
still hard-codes a 2048-byte slot; its ab1 branch accepts 2K or 8K.

---

## Historical build paths (December 4)

### Path A — from source (canonical): `image/build-image.sh`

The inherited reproducible build. Run as root on a Debian/Ubuntu host with internet:

```
sudo image/build-image.sh [work-dir]      # default work-dir: ./image-build
```

Pipeline (7 steps, see the script):
1. **Debian base** — `debootstrap` trixie `minbase` arm64 (foreign + qemu second stage).
2. **Packages** — `image/packages.txt`, intersected with what trixie still carries.
3. **Kernel modules** — unpack `prebuilt/modules-6.18.60-dirty.tar.gz`, `depmod`.
4. **Overlay + services** — `rootfs/overlay/` copied in; `fstab`, hostname, hosts, SSH hardening,
   the `mirror` user (locked password), enabled units (firstboot, camhub, screen-off, buttond,
   bluetooth, ssh, NetworkManager, timesyncd, serial-getty@ttymxc1).
5. **OpenCV venv** — `/opt/mirror-cv` (numpy + opencv-python-headless).
6. **Scrub** — apt clean, logs/caches/host-keys/machine-id removed.
7. **Images** — `mirror-rootfs.img` (3500 MiB ext4, label `MIRRORROOT`, `-b 4096`) and
   `mirror-boot.img` (64 MiB FAT16, label `MIRRORBOOT`) containing `Image`, `imx8mm-mirror.dtb`,
   and the reserved placeholder slots `boot.scr` (`@@MIRROR_BOOTSCR_SLOT@@`) and
   `mirror-config.txt` (`@@MIRROR_CONFIG_SLOT@@`).

**Outputs** in `<work-dir>/dist/`: `mirror-rootfs.img.xz`, `mirror-boot.img`, `SHA256SUMS.files`.

**Host tooling required:** root; `debootstrap`, `qemu-aarch64-static`, `mkfs.ext4`, `mkfs.vfat`,
`xz`, `python3`; network access to `deb.debian.org`.

> Reality check (our hosts): **zeus** (Debian 13) lacks `debootstrap`/`mkfs`; **snowcrash**
> (Arch/Omarchy) has `mkfs.ext4`/`mkfs.vfat`/`qemu`/`xz` but lacks `debootstrap` and `apt`. Neither
> runs path A unmodified yet — install `debootstrap` first, or build inside a trixie container/VM.

### Path B — rebrand of the verified release (what we run today, interim)

Until path A is forked into a true LumenOS build, we take the **verified** lemonademirror release
and inject LumenOS userspace identity. This only changes identity strings in the rootfs; the boot
image is passed through **unchanged** (its sha256 is identical to the source — see hashes below).

Run on a host with loop-mount + `e2fsprogs` (we use **snowcrash**, output in `~/lumenos-image/`):

```bash
set -euo pipefail
SRC=~/lemonademirror-release          # verified release (hashes checked against SHA256SUMS)
OUT=~/lumenos-image; mkdir -p "$OUT"

# rootfs: decompress a COPY (leave the signed release intact), inject branding, fsck
xz -dc "$SRC/mirror-rootfs.img.xz" > "$OUT/lumenos-rootfs.img"
mnt=$(mktemp -d); sudo mount -o loop "$OUT/lumenos-rootfs.img" "$mnt"
sudo tee "$mnt/etc/os-release" >/dev/null <<'OSR'
PRETTY_NAME="LumenOS (Debian trixie, Mirror)"
NAME="LumenOS"
ID=lumenos
ID_LIKE=debian
HOME_URL="https://github.com/ril3y/lemonademirror"
OSR
sudo tee "$mnt/etc/issue"  >/dev/null <<< 'LumenOS \n \l'
sudo tee "$mnt/etc/motd"   >/dev/null <<< 'LumenOS — Lululemon Mirror'
sudo umount "$mnt"; rmdir "$mnt"
e2fsck -fn "$OUT/lumenos-rootfs.img"

# boot: unchanged pass-through
cp "$SRC/mirror-boot.img" "$OUT/lumenos-boot.img"

( cd "$OUT"; sha256sum lumenos-rootfs.img lumenos-boot.img > SHA256SUMS.lumenos )
```

**Outputs** (`~/lumenos-image/` on snowcrash): `lumenos-rootfs.img` (3500 MiB ext4, label still
`MIRRORROOT`), `lumenos-boot.img` (= source `mirror-boot.img`), `SHA256SUMS.lumenos`.

> What path B does **not** do yet: rename the host/user/filesystem-label/Bluetooth name off
> "mirror"/`MIRRORROOT`, rebuild the kernel or overlay, or add the A/B layout. It is a userspace
> rebrand of a known-good image, nothing more — deliberately so, to keep a verified base while the
> write path (lemonshatter) is still unproven.

---

## Recorded artifact hashes (ground truth, 2026-12-04)

Source — verified `~/lemonademirror-release/` (snowcrash):

```
97c5b8a8…225a  Image
1f070228…dc41  imx8mm-mirror.dtb
3a7516a1…6217  modules-6.18.60-dirty.tar.gz
c81fe11f…20c4  mirror-rootfs.img.xz
cfcb3476…a1d2  mirror-boot.img
```

LumenOS staged — `~/lumenos-image/` (snowcrash):

```
e6e106e8653e4bed88b6bb53399e876bcd369d7c469cd14d93d35987c76811b9  lumenos-rootfs.img
cfcb3476851c87da4ac895c9e3a72f1e6f3f95fa7bb28900be80c56fe3a7a1d2  lumenos-boot.img
```

Note `lumenos-boot.img` == source `mirror-boot.img` (`cfcb3476…`): confirmation that staging left
the boot image byte-for-byte, as intended.

---

## From image to device (installer flow)

The images are **not** dd'd over the whole eMMC. They are written per-partition by
**lemonshatter** ("the LumenOS installer") over native SDP → writable U-Boot → USB mass storage.

- **Write:** rootfs → `userdata` (GPT **#9**, 6.27 GiB; our rootfs is 3,670,016,000 B / 3500 MiB);
  a **personalized** boot FAT → `boot_b` (**#4**, `mmc 2:4`); one-time `bootcmd` persisted via
  `saveenv` at HW0 `[0x400000, 0x401000)` — **env written last**, after rootfs and boot are durable.
- **Preserve:** `boot_a` (**#3** — a saved capture is the source for **host-side, per-unit speaker DSP extraction**; current firstboot does not extract or install amp tables),
  `super` (**#8** — firstboot extracts the Wi-Fi/BT vendor firmware from `vendor_a` inside it), plus
  `vbmeta`, `misc`, `metadata`, `presistdata`, `fbmisc`, `dtbo`, and the GPT/MBR, inter-partition
  gaps/tail, and boot0/boot1/keyblob/RPMB/GPP/fuses.
- The staged `lumenos-boot.img` still carries the **placeholder** `boot.scr` / `mirror-config.txt`
  `@@…SLOT@@` bytes (it is byte-identical to the upstream `mirror-boot.img`) — an unpersonalized
  boot image is **not bootable**. Install must substitute a real legacy U-Boot script carrying
  **this unit's `userdata` (#9) PARTUUID** and required firstboot settings, then hash/verify the
  resulting personalized bytes. The base boot-image hash alone is insufficient.
- **Inner `boot.scr` must gate its loads (correctness fix, codex 2026-12-05).** On this exact stock
  U-Boot a bare **newline is `PIPE_SEQ`, not stop-on-error** (`run_command_list` @`0x40225fc4` →
  `parse_string_outer(flags=2)` continues past a failed ordinary command), so a newline-separated
  script lets a **failed `/Image` or DTB `fatload` fall through to `booti` on stale RAM**. The
  `boot.scr` body must therefore be **one physical Hush `&&` AND-list** (`setenv … && … && fatload
  … /Image && fatload … .dtb && booti …`) so a failed load short-circuits. Applied in
  `image/flash-mirror.py` `BOOT_CMD_TEMPLATE`. The checked **outer** env `bootcmd`
  (`mmc dev 2 && fatload … /boot.scr && source …`) cannot repair the inner script — `source`
  executes the inner list. Consequence: a `boot_b` (#4) built before this fix has the ungated
  script and must be **rebuilt + reflashed** before the env record is written. See
  `agent-mail/env-record-20261205/review/boot-script-newline-verdict.txt`.

> Full write/preserve set, order, AVB analysis and the write primitive are in
> **[`lumenos-install.md`](lumenos-install.md)** (sourced from the reviewed
> `agent-mail/lumenos-install-recipe-20261204/` recipe; offline policy checks pass). Do **not**
> relax whole-device restore's size guard to implement Install.

**Safety invariants** (see [`04-flash-and-persist.md`](04-flash-and-persist.md),
`lemonshatter/docs/restore-path-scope.md`, and the Install partition plan now being finalized):
a mandatory **read-only** full backup (user + boot0 + boot1, hash-verified) precedes any Install;
**boot0/boot1 are never written** (HAB-signed, secure boot closed — the one unrecoverable brick);
the writable path stays unarmed until its review + hardware-qualification gates clear.

---

## First-boot provisioning — amp-table failure + reachability hardening (2026-12-05)

A freshly installed unit booted LumenOS **successfully** (env persisted across the cold cycle;
`boot_b` `Image`/`dtb` verified against reference; backlight off is `screen-off.service` **by
design**) but was **unreachable**. `mirror-firstboot.log` on `boot_b` read:
`FAILED: amp tables not found in boot_a: tas5805m_dsp_tweeters.bin, tas5805m_dsp_woofers.bin`.

**Root cause.** `mirror-firstboot`'s `extract_amps()` matches the two TAS5806 DSP register programs
in `boot_a` against a **hardcoded sha256 allowlist taken from the upstream reference unit**. This
unit's tables are present and coherent (each reviewed 3262-byte program has 1631 `{reg,val}`
records: 1630 register writes and one `FE05` delay) but differ by 217 coefficient bytes, so they miss the allowlist and `extract_amps()`
**raises**. Because it runs **before** `apply_config()`/`ssh-keygen -A`, Wi-Fi/login/SSH are never
configured → no network, no SSH. (`extract_vendor()` only *warns* on a hash miss — the fatal amp
check was inconsistent for a non-critical audio blob.)

**Authoritative role/extent** (codex, from this unit's vendor-kernel kallsyms +
`tas5806_init_dsp_work` @`0xffff800010f9dc2c`): the consumer selects the **woofers** pointer for I²C
client **0x2f** (= `amplifier@2f` in the DTS) and **tweeters** otherwise (`amplifier@2c`); both
replay loops stop at **0xcbe = 3262 bytes** — the real payload length (the magic-scan 3264 window
includes an extra trailing `0000` pair).
- `registers_tweeters` → `boot_a` 0x1dec098 → **tweeters**, 3262 B, sha256 `68c035cd…ec092`
- `registers_woofers` → `boot_a` 0x1decd56 → **woofers**, 3262 B, sha256 `fd832128…f9b98d`

**Reference-mapping inconsistency.** The DT's *operational* properties are correct:
`ti,dsp-config-name` with `amplifier@2c`=tweeters / `amplifier@2f`=woofers matches the vendor
consumer `tas5806_init_dsp_work` (picks woofers for I²C `0x2f`, tweeters otherwise). The
inconsistency is only in the *hash labels* — `kernel/imx8mm-mirror.dts` **comments** map
`tweeters→510a1456…`/`woofers→6a01cc29…` while the **former**, now removed `mirror-firstboot` `AMP_TABLES` mapped them the
**opposite** way. Role is defined by the kernel symbol / DT consumer, **not** by either hash label,
so neither the comment nor the allowlist is authoritative. (The vendor array symbols are **present**
in the kernel's token-compressed kallsyms — not missing; a plaintext string scan finds nothing, but
codex recovered all 131,462 names/addresses and independently re-decoded them, and the staged
`boot_a-vendor-kernel.img` is byte-identical to codex's reviewed kernel.) `scripts/_extract_amp_tables.py`
compounds the brittleness: it hardcodes `TABLE_LEN=3264`, reads only `nm` addresses (no symbol
size), and doesn't check the PT_LOAD end. Extraction must come from a **reviewed per-profile
manifest** (source-kernel identity, symbol start + exact replay length, physical consumer mapping,
per-role sha256, allowed board/kernel context) — never magic+order or a single universal hash pair.

**Fix — IMPLEMENTED & SIGNED OFF (track b, 2026-12-05; firstboot SHA
`0c2733965b43971d15337eba1b48a2d9d6f3c8e23f8abbb65f0c7c718c4ee712`). codex-mirror-2 CLOSED the Stage-1
networking-only implementation review: all F1–F7 + round-2 + G1/G2/G3 software blockers addressed,
25/25 fault-injection tests independently re-run and passing, repros confirmed. Evidence:
`agent-mail/firstboot-implementation-review-20261205/stage1-closure.txt`.**

> **Documented scope of the sign-off (codex-mirror-2):** `critical.done` means *configuration was
> provisioned*, NOT that reachability/link/login was *observed*. In the exceptional states (kernel boot
> ID unreadable → `unavailable` sentinel + no auto-reboot; or a failed cleanup/reboot queue) a later or
> manual boot may be needed — do not promise reachability there. This clears **offline Stage-1 software
> integration only**. The actual image service graph, personalized artifact identities, runtime WLAN/SSH,
> durability/recovery/flash, and user hardware authorization remain **separate gates**. Optional amp
> baking is later scope (Stage 2).

**Pre-build fix — `sshd -t` privsep-dir race (codex + codex-mirror-2, 2026-12-05; firstboot SHA
→ `a8a0252d…`).** Critical firstboot runs `sshd -t` before `ssh.service` starts. OpenSSH's `-t` first
checks the privilege-separation dir `/run/sshd` exists, is root-owned and not group/world-writable. That
dir is created by `ssh.service`'s `RuntimeDirectory=sshd` or by tmpfiles
`20-systemd-ssh-generator.conf` (`d /run/sshd 0755` — the rule *does* exist), but firstboot runs
`DefaultDependencies=no Before=sysinit.target` with no ordering edge from tmpfiles-setup, so on a clean
boot `sshd -t` can fail despite valid keys/config. **Fix:** `ensure_privsep_dir()` creates `/run/sshd`
root:root `0755` idempotently, immediately before `sshd -t` (env-overridable `MIRROR_RUN_SSHD` for
tests). Chosen over a unit `ExecStartPre=/usr/bin/install …` so there is no dependency on `/usr/bin/install`
in the target and it is covered by a regression test (`test_privsep_dir_created_before_sshd_t_on_clean_boot`;
suite now **26/26**). `ssh.service`'s `RuntimeDirectory=` still manages the dir afterward.

**Stage-1 HOST build + test plan — correctness notes (codex install-side review, 2026-12-05):**
- `image/build-image.sh` is **HOST-only, NOT internet-offline** — `debootstrap`/`apt`/`pip` fetch over
  the network, and it needs root. It `rm -rf`s its WORK dir, so always point it at a **fresh disposable
  WORK path**.
- Package list ships avahi **libraries, not `avahi-daemon`** → do **not** promise `mirror.local`; test
  reachability by DHCP/IP unless mDNS is intentionally added/enabled.
- The built base `mirror-boot.img` still contains the **reserved placeholders** (`boot.scr`,
  `mirror-config.txt`); it must be personalized (gated boot.scr + `current`/userdata #9 PARTUUID +
  settings) and final-hashed before flashing. **Do not flash the base image directly.**
- This unit already has **correct persisted env** — preserve it; do not republish env just to rebuild
  rootfs.
- Install-side verified by codex: current overlay/labels/gated inner template/preserve-list consistent;
  all four prebuilt `SHA256SUMS` verify; `bash -n build-image.sh` passes; no extra stock slice needed.
  Evidence: `agent-mail/stage1-build-readiness-20261205/readiness.txt`.
- **After the build, retain as evidence** (codex): output image hashes, the package manifest, the embedded
  firstboot script + unit identities and their enablement symlinks, a clean (empty) provisioning-state
  tree, filesystem labels/size-fit, and the FAT placeholders + kernel + DTB. The personalized boot_b hash
  is a later (flash-time) artifact; the base placeholder image is not directly bootable.

### Display / panel — Stage-1+ scope (codex offline panel-scope, 2026-12-05)

Evidence: `agent-mail/panel-scope-20261205/report.txt` (parsed from the *shipped* `Image` IKCONFIG +
decompiled `imx8mm-mirror.dtb` + module archive, not just repo config).

- **The display pipeline IS present and enabled in the shipped artifacts:** LCDIF/`mxsfb` → Samsung DSIM
  (MIPI-DSI, 4 lanes) → TI **SN65DSI83/84** bridge → **LVDS panel 1920×1080** (148.5 MHz) → **PWM2
  backlight** (default level 80). All three DRM graph links are reciprocal; the Mirror's
  `ti,lvds-vendor-override` is present. Kernel ships `DRM_MXSFB`/`SAMSUNG_DSIM`/`TI_SN65DSI83`/
  `PANEL_LVDS`/`BACKLIGHT_PWM`/`PWM_IMX27` (modules), with `DRM_FBDEV_EMULATION`,
  `DRM_CLIENT_DEFAULT="fbdev"`, `FRAMEBUFFER_CONSOLE`+`_ROTATION`, `VT`/`VT_CONSOLE` (built-in); all
  matching `.ko`s present (vermagic `6.18.60-dirty`).
- **This proves software SUPPORT, not visible pixels** — successful runtime probe / panel link-lock is
  only confirmable on hardware.
- **What the inherited services do:** `screen-off.service` writes backlight **brightness=0** at boot (it
  does NOT DPMS-disable scanout); `camhub` captures the camera to a loopback; `mirror-buttond` only
  publishes input events. **None render a UI** — there is no on-device UI app in this image.
- **Cheapest intentional-output test (codex PROPOSAL — not applied, keep it a SEPARATE visible-test
  profile so it doesn't disturb the networking-first build):** omit/mask `screen-off.service`, enable
  `getty@tty1`, add a static non-secret `/etc/issue` banner, and prepend `console=tty0` before the
  retained `console=ttymxc1,115200` in the boot args, keeping `fbcon=rotate:3` and adding
  `consoleblank=0`. No DTB/bridge/kernel change indicated. **No display dependency on firstboot/NM/SSH**,
  so this never gates Stage-1 reachability.
- **Boot-media cleanup is checked and gates the reboot (G2):** `sync` and `umount` in the critical
  finally run with `check=True`; `umount` is attempted even if `sync` raised; a provisioning reboot is
  queued only when the checked unmount succeeded (never reboot over a still-mounted partition).
- **Boot-ID commit invariant (G3):** `provisioned.bootid` is always written before `critical.done` —
  an explicit `unavailable` sentinel when the kernel boot ID is unreadable — and no reprobe reboot is
  requested in that case. DONE never implies a missing boot-ID record.
- **Optional state-dir failure no longer aborts the phase (G1):** if `OPT_DIR` can't be created
  (ENOSPC/read-only), the dispatcher still runs every step best-effort (`_opt_done` treats an unreadable
  status as not-done), so `resize2fs` — which can relieve that very condition — still gets its attempt;
  the phase summary reports completed/deferred/degraded/status-unpersisted accurately rather than
  claiming "all complete".
- `mirror-firstboot` rewritten as a **state-aware dispatcher** split into:
  - **CRITICAL** (`mirror-firstboot.service`, ordered `Before=NetworkManager/ssh`, `TimeoutStartSec`
    bounded, runs every boot and fast-exits when done): validate config → idempotent network+login
    (deterministic sshd drop-in, **validate SSH key before disabling password**, never strand login)
    → `ssh-keygen -A` + `sshd -t` → **Wi-Fi firmware/NVRAM/CLM** from `vendor_a` (failure here is
    critical) → **atomic** `critical.done` → resume secret-wipe.
  - **OPTIONAL** (`mirror-firstboot-optional.service`, `After=multi-user/network`, finite timeout,
    one bounded attempt/boot): **BT .hcd**, **amp (deferred)**, **resize2fs** — each recorded
    `done|deferred|degraded`; failure never clears `critical.done`, never re-applies credentials, never reboots.
- **Secret-wipe** of `mirror-config.txt` is NOT gated by DONE (dispatcher resumes it every boot while
  the file exists) — closes the wipe↔DONE crash gap in both directions.
- **Exactly one provisioning reboot, boot-ID-bound (F4).** `provisioned.bootid` is recorded (from
  `/proc/sys/kernel/random/boot_id`) *before* `critical.done` is committed; the reboot is requested
  only while the *current* boot ID still equals the recorded one, and only *after* all critical writes,
  the secret-wipe and the boot-media unmount complete. A different current boot ID proves a boot already
  happened, so a lost `reboot.requested` marker can never cause a loop; a failed reboot request is
  logged, leaves DONE standing, and is not retried.
- **Amp tables are NOT installed at runtime (converged with codex + codex-mirror-2, 2026-12-05).**
  Runtime consumption of a self-describing staged manifest can neither prove provenance (identity
  fields are copyable) nor publish a two-file pair atomically (F1–F3). Instead, per-unit amp payloads
  are composed into the unit's image on the **host** at install time: the reviewed offline extractor
  runs against the saved `boot_a` snapshot, its verified role-bound pair is copied into the per-unit
  root staging tree *before* `mkfs.ext4 -d`, and the final root digest covers them — no signing key,
  trust rooted in the local build/capture/install chain. firstboot's optional amp step therefore only
  records a neutral **deferred** status; it touches no firmware files and makes no false "audio
  disabled" claim. (Stage 2; see the install-recipe thread.) The root filesystem is **writable ext4**.
- **Critical Wi-Fi validation (F7):** required brcmfmac `.bin`/`.clm_blob`/`.txt` must be present and
  of plausible non-empty size (floors 4096/256/16 B) before DONE is committed. `validate_config` also
  rejects an intrinsically invalid NM profile (SSID 1–32 B; WPA-PSK 8–63 chars when set) before any change.
- **Per-call timeouts (F7) + optional-step isolation (F6):** `ssh_key_is_valid`, `chpasswd`, `sync`,
  `umount` carry a finite `MIRROR_RUN_TIMEOUT` bound; the optional dispatcher wraps **each** step (and
  its own status read/write) independently so one step's I/O failure cannot abort the others.
- Files: `rootfs/overlay/usr/local/sbin/mirror-firstboot` (SHA `0b3ae065…`),
  `rootfs/overlay/etc/systemd/system/mirror-firstboot{,-optional}.service`, enabled in
  `image/build-image.sh`. **Fault-injection suite:** `tests/test_mirror_firstboot.py` (22 tests, all
  devices/subprocesses mocked) asserts: optional failure/one-step-exception cannot block critical or the
  other optional steps; amp is deferred and never installs at runtime; **boot-ID** reboot is exactly-once
  and never loops across boots; empty Wi-Fi `.bin` and invalid WPA-PSK are rejected with no DONE/wipe;
  no secret-wipe before recoverable critical completion; bad key keeps password login;
  wifi/sshd/resize/hang/crash-gap transitions.

**Stage plan:** Stage 1 (now, the user's testing milestone) = bootable + SSH-reachable networking-only
Linux, audio deferred. Stage 2 (later, codex's install-recipe domain) = dynamic per-unit audio via host
image composition. Both keep the solution per-unit/fixable, not hard-coded.

Evidence: `agent-mail/boot-diagnostic-20261205/amp-review/verdict.txt` + `evidence/`
(`boot_a-snapshot.img`, `boot_a-vendor-kernel.img`, `amp-slice-{1,2}.bin`).

### Stage 2 audio path and evidence (offline map, 2026-12-05)

The two role-bound DSP files are necessary inputs, not a complete audio system. Stage 1 keeps
runtime amp installation deferred. Stage 2 uses the reviewed host extractor and per-unit composition
recipe: verified saved capture → one resolved immutable output generation → exact role/hash checks →
private root staging tree → final root image/hash. Install the pair as
`/lib/firmware/tas5805m_dsp_{tweeters,woofers}.bin` **before** `mkfs.ext4 -d`; firstboot does not copy
them. The root is writable ext4; trust comes from the local capture/build/install chain. A consistent
image is not an atomic flash transaction.

```mermaid
flowchart LR
    PCM[48 kHz stereo PCM] --> ALSA[ALSA playback / imx audio card]
    ALSA --> SAI[SAI1 + DMA + I2S clocks]
    SAI --> T[Tweeter amp at 0x2c]
    SAI --> W[Woofer amp at 0x2f]
    FW[Per-unit baked DSP files] --> Codec[Patched tas5805m codec driver]
    Codec -->|I2C configuration and PDN| T
    Codec -->|I2C configuration and PDN| W
```

**What is present in source and the pinned prebuilt bundle:**

| Layer | Concrete implementation and evidence | Remaining acceptance check |
| --- | --- | --- |
| Kernel/modules | Prebuilt `Image`, DTB and module archive match `prebuilt/SHA256SUMS`; inspected modules use `6.18.60-dirty` vermagic. Archive contains `snd-soc-tas5805m`, `snd-soc-imx-card`, `snd-soc-fsl-sai`, `snd-soc-fsl-utils`, PCM/DMA dependencies, `imx-sdma` and `snd-soc-dmic`. | Check the **final image's** kernel, DTB, modules and dependency indexes, not just source inventory. |
| Card and PCM | Effective prebuilt DTB has `/sound-tas5806`, `fsl,imx-audio-card`, model `tas5806-audio`; playback links SAI1 to **both** codecs. The inspected codec binary advertises 48 kHz, two channels, S16_LE/S32_LE. | Both codecs and the capture-link components must bind; SAI5/DMIC share this card and can defer its registration. |
| Bus, enable and supply | I2C controller `0x30a50000` is enabled at 400 kHz. `@2c` requests `tweeters`, GPIO4_IO16; `@2f` requests `woofers`, GPIO4_IO17. Both PDN descriptors are ACTIVE_HIGH: driver logical **1** means physical high/enabled. | Current nodes have no explicit `pvdd-supply`; verify the actual rail/dummy-regulator assumption. DTS comments claiming logical 0 enables the amp are stale. |
| Digital transport | SAI1 `0x30010000`, pinctrl and SDMA are enabled; DT playback is I2S, two 16-bit slots, initial SAI root assignment 49.152 MHz from AUDIO_PLL1. | Runtime `hw_params` can reprogram clocks; the DT assignment is not a measurement of the running clock. Nominal 48 kHz × 2 × 16 gives 1.536 MHz BCLK. The chip's three-wire serial interface does **not** require a separate external MCLK ([TI TAS5806MD](https://www.ti.com/product/TAS5806MD)). |
| DSP and start sequence | Codec requests role-named firmware during I2C probe; missing files fail that probe. Probe enables supply/PDN. First PCM start schedules fixed preboot writes, waits, replays the payload, applies volume/PLAY/mute state and clears the fault latch. Later starts reuse the loaded state. | Firmware-file presence, card enumeration and the driver's `dsp_loaded` flag are different milestones; none proves every I2C write succeeded. |
| Userspace | Overlay supplies `alsa-utils` configuration: default playback → plug/dmix → `hw:0,0`, 48 kHz S16_LE stereo. Saved mixer state targets `tas5806audio`, controls `Master Playback Volume A/B`, each `[92,92]`. | Verify actual card ID/index, state restoration and ownership of the PCM. Packages include PipeWire/WirePlumber; an overlay comment alone does not prove their services are inactive. |

**Completed Stage-1 build cross-check:** compressed root image `a8a4b56b…a485` and base boot image
`9d1d74a9…4c31` match the build record. The boot image's embedded DTB was independently read and
matches `1f070228…dc41`. All 15 audio dependency modules and both ALSA configs in the post-build
staging tree match the reviewed archive/overlay. That tree omits both amp payloads, as intended for
networking-only Stage 1. This cross-check did not independently re-read the compressed ext4 image's
embedded files; the delivered manifest lists `image-build/rootfs` paths. It establishes neither a
per-unit audio build nor runtime audio clearance. Evidence: `stage1-postbuild-crosscheck.json` in the
audio review directory.

SDMA also requests `imx/sdma/sdma-imx7d.bin`. Its absence alone is not proof of broken playback:
the reference driver has ROM scripts, and this DT selects a non-MULTI_SAI peripheral type. For the
final build, either establish that the selected transfer uses supported ROM scripts or include a
reviewed firmware artifact; do not silently invent a new firmware dependency or claim DMA qualified.

**Important implementation limits.** The inspected patched codec ignores return values from
`regmap_write`/`regmap_bulk_write`, then marks `dsp_loaded=true`. A successful `aplay` or a registered
card therefore cannot certify the DSP transfer. The driver starts with volume index **0** (−110 dB);
the saved ALSA state intends index **92** (−18 dB), with a patched maximum **98** (−12 dB). Check
restoration and mute state explicitly. These are driver gain settings, not a per-unit acoustic safety
certificate. The load-once logic also assumes amp state survives its normal HIZ stop; real reset,
rail loss and suspend/restart behavior remain runtime tests.

The settled mapping is **frequency role**, not physical left/right: `0x2c=tweeters`, `0x2f=woofers`,
both receiving the card's stereo stream. Existing `left`/`right` labels do not establish speaker-terminal
or channel routing. Do not swap the files to match those labels. Physical mapping and crossover/output
behavior need board evidence and a later controlled playback check.

**Stock versus LumenOS ownership.** The reviewed DSP programs and vendor consumer are in the saved
`boot_a` **kernel**. Stock audio hardware description belongs to the stock Linux DT/DTBO; the exact
audio nodes have not been staged for this review. Android HAL, mixer and policy configuration may
live in `vendor_a`, but no such inventory has yet been inspected. The minimal LumenOS path uses
Linux ASoC plus ALSA; it does not require an Android audio daemon just to replay PCM. Do not claim
the complete stock userspace routing has been ported.

The current LumenOS DTB/modules plus the settled stock consumer evidence are enough to specify this
software path. Stock DTBO and HAL/mixer files are **confirmation/diagnostic evidence, not mandatory
inputs to that specification**. The DTB inspected above is LumenOS's prebuilt file, not a stock DTB
extracted from `boot_a`; a bounded raw-FDT survey of the saved Android-v1 `boot_a` found no valid
version-17 candidate. No stock overlay, HAL or physical speaker-net evidence is currently available.
The exact future targets are recorded in
`/fast-pool/home-ril3y/agent-mail/audio-path-review-20261205/evidence-gap-triage.txt`: `dtbo_a` #1 is
4 MiB at USER `[8388608,12582912)`; Android audio files require the **mapped logical `vendor_a`**
filesystem inside `super`, not an assumed contiguous extent or an unrelated GSI. Neither request
authorizes a new hardware read. Physical speaker-net mapping cannot be recovered by a generic
register dump and remains a separate requirement for correct-output acceptance.

| Missing evidence | Blocks Stage-2 runtime acceptance? |
| --- | --- |
| Stock Android DTBO | **Not inherently.** Current port pins/rails/clocks/links must work; stock DTBO is one way to resolve a mismatch, not the only acceptable proof. |
| Stock Android HAL/mixer/policy | **No** for the minimal ALSA path. Useful confirmation; a discovered extra required hardware operation would need focused review. |
| Schematic or physical speaker-net document | The **document itself is optional**; verified correct physical driver/channel output is **required**, using wiring evidence and/or a controlled output test. |

Regardless of those optional source slices, successful DSP transfers and actual power/transport/output
evidence remain acceptance requirements. Their absence cannot be waived by the Stage-1 file manifest.

**Stage-2 deliverable and gates:**

1. Produce one per-unit build record binding capture, extractor/profile, resolved generation, both
   role/length/hash identities, final root image, boot DTB/Image and matching modules. Inspect those
   files from the finalized artifacts. The completed Stage-1 networking build is not this audio proof.
2. Audit the final DT links/pins/clocks, module dependencies/autoload, requested firmware, ALSA state
   and PCM selection. Supply a non-autoplay 48 kHz S16_LE stereo test fixture with startup silence,
   conservative gain and a stop/fault plan. Offline checks establish compatibility and identities,
   not probe success, clocks, I2C success or sound.
3. Only in a separately authorized on-device test, establish in order: both codec probes and card/PCM
   enumeration; actual supply/PDN and transport; successful DSP/control transfers (the current driver
   needs stronger error evidence); mixer/unmute; then observed low-level playback and correct physical
   channel/driver routing. Record faults and restart behavior. `mirror-hwcheck`'s `aplay -l` check is
   inventory only, not this acceptance test.

Full source/binary findings, identities and the precise missing stock slices are in
`/fast-pool/home-ril3y/agent-mail/audio-path-review-20261205/findings.txt`. This is an offline map;
it does not authorize playback, flashing or changes to the restore HOLD.

### Per-unit amp extractor — `scripts/amp/extract-amp-profile.py` (codex SCOPED PASS, 2026-12-05)

The fail-closed, per-capture extractor that replaces the frozen-hash allowlist. Offline only
(reads a saved `boot_a` snapshot; never a device/USB/eMMC/env; never executes the image). It
recovers the vendor kallsyms **independently** (re-decoding the token-compressed tables, not
trusting the parser), and **proves** the amp role/replay binding from the actual
`tas5806_init_dsp_work` consumer, then emits two role-named 3262 B payloads + a canonical
manifest — or, on any unmet gate, emits **only** `audio-unavailable.json`.

It gates the **platform/consumer/grammar contract from a reviewed board profile**
(`profiles/mirror-v1.1-tas5806.json`), **not** the per-unit coefficient bytes (those legitimately
vary — a single-coefficient change is accepted and produces a new recorded hash). Hardening that
survived 3 adversarial review rounds with codex:
- **Raw function-byte fingerprint** gates the whole consumer (keeps every branch/call displacement;
  defeats a `B.NE`-self hang, a redirected delay call, a branch-into-exit). Mandatory — refuses to
  run if absent.
- Decode cross-check: client-address compare + branch **direction and target**; pointer `adrp`/`add`
  resolved at the **exact** control-flow landing (no forward scan); per-path +2 stride / `0xcbe`
  bound; **backward** loop-back edge; **per-site** `bl` binding (`+0x58`/`+0xac`→`msleep`,
  `+0x68`/`+0xbc`→`snd_soc_component_write`).
- Relocation-grounded base proof (defeats a biased `relative_base` + shifted symbol addresses).
- **Atomic ownership claim** (`mkdir exist_ok=False` before the profile is read) → a usage error or
  malformed profile can never mutate another attempt's output.
- Publication: build a complete staging dir → one rename → one `current` symlink swap. **Status
  contract:** the only success signal is `current` → a `gen-*` dir; a `gen-*` with no `current` is an
  uncommitted orphan to ignore; `audio-unavailable.json` with no `current` = unavailable.

**codex SCOPE (what the pass does and does NOT cover):** covers offline identification/extraction of
exact role-bound payloads under the **trusted reviewed profile** + the current-pointer visibility
protocol. It removes the review blocker for **software integration**. It does **not** review the
not-yet-written firstboot integration (codex-mirror-2's separate review owns done-marker/retry), does
**not** authorize eMMC writes or audio playback, and does **not** clear the restore/hardware workflow.
Assumptions are explicit to the reviewed **5.4.47** worker/board + data-only tuning variants — another
build/layout needs its own reviewed profile. **Publication = visible/coherent, NOT power-loss durable**
(the final parent-dir fsync error is deliberately swallowed after the visible commit; consumers must
revalidate after a host restart).

Frozen reviewed identity (codex `host-extractor-review-v3-20261205/verdict.txt`): profile sha256
`9ffbab08…aef6a4`; consumer raw fingerprint `46ba364f…2d56`; role payloads tweeters `68c035cd…ec092`,
woofers `fd832128…f9b98d`. (Tool bumped `0.2.0`→`0.3.0` + docstring/mandatory-gate cleanups codex
listed as non-blocking; new tool sha256 `d502b589…7daf4`; reviewed-case behavior re-verified identical.)

---

## First successful boot on hardware — 2026-12-05

LumenOS booted on the Mirror (i.MX8MM v1.1 EVT rev A08) and came up fully reachable.

- **Image (input/base hashes):** `mirror-rootfs.img.xz` `74561acf…b410f4b` + base `mirror-boot.img`
  `2c424627…6ab4bb0` (console-profile rebuild); firstboot `a8a0252d` (networking-first; amp
  **deferred**, not installed at runtime). Flasher `967e392b…` wrote userdata `#9` + **personalized**
  boot_b `#4`; readback-verify passed on both; persisted env left untouched. NOTE: `2c424627` is the
  **base/input** boot image hash — it identifies the input only; the on-device boot_b is personalized
  (PARTUUID + bootargs substituted) so its on-disk hash differs. Keep the final **personalized**
  boot/script hashes and the exact runtime package/version record alongside this entry in provenance.
- **Persisted env:** the reflash refreshed `/boot.scr` inside boot_b, which the persisted `bootcmd`
  sources from `mmc 2:4`, so the pointer stayed valid and env was not rewritten. (The `bootcmd`
  quoted elsewhere is shorthand; the exact guarded persisted env candidate is the authority, kept in
  provenance.)
- **Boot chain verified on-disk before power-on:** `#9` ext4 `MIRRORROOT`; boot.scr
  `root=PARTUUID=` matched the live `#9`; bootargs carried the console profile
  (`console=tty0 … fbcon=rotate:3 consoleblank=0`); kernel+dtb loaded from boot_b.
- **Result:** panel showed a login prompt (console profile working — no longer "stays dark");
  joined Wi-Fi via NetworkManager and registered its DHCP hostname `mirror`; SSH up
  (`OpenSSH_10.0p2`, ED25519 host key fresh); password login as `mirror` succeeded. The earlier
  unreachable window was firstboot's single reboot.
- **Runtime verification (over SSH from zeus):** `systemctl --failed` empty; `critical.done`
  written; optional phase complete — `optional/amp` = *"deferred: amp provisioned at host
  image-composition time; firstboot does not install amp"* (the amp-deferred fix firing on real
  hardware — the earlier failure, where the amp step aborted **firstboot provisioning after Linux
  had already booted** (leaving the unit unconfigured/unreachable — NOT a demonstrated bootloader
  brick), is gone), `optional/bt` = done, `optional/resize`
  = done; `/dev/root` resized to full `#9` (5.7 G); no reboot/shutdown job queued
  (`reboot.requested` is a completion marker, not a pending trigger — no reboot loop).
- **Known cosmetic issue:** USB-C peripheral (dwc3) spams connect/disconnect on the console
  while tethered to the flash host — unplug the USB-C after flashing; it is the normal operating
  state and does not affect boot or networking.
- **Flasher UX fix (post-boot):** password prompts switched from hidden `getpass` to visible echo
  + char-count readback + confirm re-type, so Wi-Fi/login values can be eyeballed before they are
  written (terminal-only; never logged to a file). NOTE: this is a **new installer revision** (hash
  changes from `967e392b`) and is **NOT covered by codex's `967e392b` template review** — it needs its
  own review before being blessed as the canonical flasher.

---

## Peripheral bring-up status (2026-12-05, on the booted unit over SSH)

- **GPU/display:** working — etnaviv (GC600 + GC520), mxsfb → samsung_dsim → ti_sn65dsi83 → panel_lvds; Hantro VPU G1/G2 decoders present.
- **Video decode (benchmarked 2026-12-05):** the Hantro G1 stateless decoder (`v4l2slh264dec`, S264→NV12) decodes 1080p30 H.264 High L4.1 **above realtime** — unclocked run hit **~37.4 fps avg, 0 dropped, natural EOS**; source-clocked run held exactly 30 fps, 0 dropped. **Decode is NOT the inherited "~1 fps" bottleneck.** The real constraint is scanout: `modetest -M mxsfb-drm` shows both mxsfb planes are **RGB-only** (primary `RG16/XR24`; overlay `XR12/AR12/XR15/AR15/RG16/XR24/AR24`) — **no NV12/YUV plane**, and the panel is rotated (`fbcon=rotate:3`). So on-panel video needs an NV12→RGB color-convert (etnaviv GL or CPU) + rotation before the plane; that convert/rotate/scanout stage is where smoothness is lost, matching the old "CPU rotation" hypothesis. Smooth playback path = GPU-composite (etnaviv) convert+rotate → scanout on plane 33. **Headless measurement proves the bottleneck:** raw decode→fakesink is **37.4 fps**, but adding a CPU `videoconvert` NV12→BGRx drops it to **~3.7 fps**, and CPU convert + 90° `videoflip` to **~2.5 fps** (single core pegged) — squarely the inherited "~1 fps" regime. So the CPU cannot do convert+rotate in realtime; smooth video **requires the GPU (etnaviv) to own NV12→RGB conversion and the 90° rotation**, emitting linear XR24 at LCDIF-compatible pitch for the plane. That means adding a validated **Weston DRM/GL (etnaviv GLES2, not llvmpipe)** stack to the image — no Weston/compositor is installed yet.
- **Audio: VALIDATED** — *(2026-12-21 correction: only the tweeters played. The woofer amp is on SAI1 data line 1 and needs a 4-channel stream; see hardware-reference.md "Amps".)* it's a **2-way active system**: two TAS5805M amps (`3-002c` tweeters, `3-002f` woofers). The mainline `snd_soc_tas5805m` driver requires a per-amp DSP config file (`tas5805m_dsp_{tweeters,woofers}.bin`), else probe fails `-ENOENT` and no card registers (imx-card defers waiting for both DAIs). Loading the host-extracted tables (`scripts/amp/extract-amp-profile.py` output from this unit's stock `boot_a`) at `/lib/firmware/` and re-binding both amps brought up ALSA card `tas5806audio` (`pcmC0D0p`); music plays through both drivers with no faults. **The DSP tables are the active crossover — they protect the tweeters from bass; a naive "blob-free pass-through" would risk the tweeters.** Mixer: `Master Playback Volume A`/`B` (0–98, compressed scale — ~80 is modest, 98 is the usable max; vendor ran 92); analog gain `0x54=0x00` (max). Hardware-control init is identical across both amps (BTL mode `0x02=0x00`); only the DSP coefficient books differ.

  **Per-unit amp provisioning — `scripts/amp/install-amp-firmware.py`:** derive the pair from this unit's saved/read-only `boot_a`; no firmware is committed or shipped. The hardened wrapper defaults to dry-run; an authorized post-flash injection requires `sudo python3 scripts/amp/install-amp-firmware.py /dev/sdX --write`. It runs private copies of the pinned reviewed extractor/profile/parser, accepts only one committed `current` generation, and binds manifest identities, roles, extents and retained bytes to the captured source. A clean `MIRRORROOT` filesystem is required. After writable mount intent, ANY failure is **INCOMPLETE**, not an untouched/silent-media guarantee; old audio state is unknown on preflight refusal. Checked file writes, sync/unmount and fresh read-only verification are recorded in a private host receipt. This filesystem injection changes final userdata identity, so the earlier raw-image hash does not identify the final filesystem. Firstboot still does not install amp tables. See [image/provisioning implementation and validation](image-provisioning.md). The existing saved real capture passes the hardened wrapper offline with the approved `fd8321…`/`68c035…` role hashes; no mount/device test was performed by this code change.
- **Bluetooth:** `hci0` (BCM4345C0) comes up and scans/discovers **without** the `.hcd` patch (ROM firmware suffices); only gap is a placeholder `BD_ADDR AA:AA:AA:AA:AA:AA` — fixable openly by setting a per-unit static address at boot (`btmgmt`), no blob. (firstboot does extract `BCM4345C0.hcd` from vendor_a into `/lib/firmware/brcm/` — available if patched BT is wanted.)
- **Camera:** OV5640 streams via CSI (`/dev/video0`, camhub loopback `/dev/video10`); MIPI-CSI shows CRC/frame errors to tune.
- **USB OTG:** `ci_hdrc` OTG port flaps (`OTGSC` timeout loop) when idle; runtime fix = unbind; permanent fix = DTB `dr_mode`/disable.

## Source-built image pipeline (in progress)

The next build target is source → kernel/DTB/matching modules → generic root/boot images →
local per-unit preparation in lemonshatter. The current builder still consumes `prebuilt/`;
a completed CI pipeline is still pending.

**Byte-reproducibility QUALIFIED (2026-12-06, same-host/same-toolchain bound).** Two full
independent clean builds from frozen source `5cb3587` (fresh kernel + rootfs each pass, no
compiled-kernel/root reuse, 16-job cap) are **byte-identical across all 121 release files**
(zero missing/extra/differing), the 1,473 kernel/dist files all identical, and each release's
119 in-band checksum entries verify. Expanded ext4, compressed rootfs (`rootfs.xz`
`834743be…`), FAT/boot (`92ff08e8…`), kernel/DTB/modules, receipts, source copies and hash
manifests all match; both releases total 505,873,503 bytes; run ≈95 min. Evidence (RESULTS.json,
reproducibility.json, artifact-comparison.json/.tsv, both release inventories, before/after
environments, tool hashes, frozen source trees, 32-file SHA256SUMS):
`/fast-pool/home-ril3y/agent-mail/image-two-clean-builds-20261206/`. **Bound:** same host +
recorded toolchain/config only — **not** container/cross-host reproducibility, and **not**
cold-boot or personalized final-root qualification (cold boot remains the user's watched
hardware decision). Held files and shared repo HEADs unchanged; no post-build normalization.

The first implemented build gate is `image/required-gpu-packages.txt` plus
`image/check-image-packages.py`: all 11 compositor runtime packages are mandatory, even if absent
from the historical reference list. Missing packages now fail the build rather than disappearing
in the available-package intersection. Post-install checks require installed target packages and
record their versions/architectures in `dist/image-gpu-packages.json`. This is package evidence,
not a runtime etnaviv or smooth-playback pass. The Weston service/gate is implemented in
the overlay; target PAM/VT/DRM qualification remains separate (see [image provisioning](image-provisioning.md)).

The expanded plan is recorded in
`/fast-pool/home-ril3y/agent-mail/lemonshatter-install-assessment-20261205/reproducible-system-build-plan.txt`.
It covers pinned Linux/toolchains and ordered patches/configs, rebuilding external modules,
snapshot-locked Debian and hashed wheels, deterministic filesystem/archive metadata, two-build
byte comparisons, CI artifacts and GUI consumption. CI generic artifacts contain no per-unit
firmware or secrets; local extraction from the selected unit's backup supplies amp/Wi-Fi/BT.
The newer post-flash amp composer is a separate provisioning mutation and must be included in the
final receipt; an earlier raw-root image hash does not identify userdata after that injection.

Keep the confirmed Weston `rotate-90` distinct from the unresolved left-edge clip. Current CMA
requests a dynamic reusable 128 MiB pool; 256 MiB is a budget/qualification candidate, not a
measured fix or an approved memory-map change. Source-built DTB/config presence alone cannot
prove board behavior. Real GUI command/device integration still crosses held `lib.rs`/SDP/write
code and requires the separate engine sign-off; these build changes do not release that HOLD.

## Divergence backlog (LumenOS vs upstream)

- **Branding** — fold LumenOS identity (host/user/label/BT-name off "mirror"/`MIRRORROOT`) into
  `build-image.sh` so path A emits LumenOS directly and path B can retire.
- **A/B RAUC dual-slot updates** — our design; not yet in the build or partition layout.
- **Smooth video on panel** — upstream parks the display path at ~1 fps (not a decode ceiling; see
  [`STATUS.md`](STATUS.md)); our committed fix is HW decode (Hantro VPU) + GPU composite /
  Weston `transform=90`, intended as an upstream contribution.
- **App platform** — the reason for all of this; design TBD once a unit boots LumenOS.

---

## Reproducing

- Path A: `sudo image/build-image.sh` on a trixie host with the tooling above.
- Path B: the block under "Path B" against a hash-verified `~/lemonademirror-release/`.
- Flashing: [`06-flash-image.md`](06-flash-image.md) (upstream tool) or lemonshatter (ours).
- Developer setup and services: [`developer-guide.md`](developer-guide.md).

## Image/display integration — 2026-12-05

The builder now includes the pinned Mesa26.3.1 NV12 artifact as a versioned `/opt`
prefix, actual component/file hashes and license texts, preserving stock Debian
Mesa and the stock default profile until relocation is qualified. Managed
compositor/UI launchers select the same explicit root-owned profile after
environment sanitization; candidate readiness proves fresh26.3.1/GC600 and all
four actual child-process library mappings. The UI release remains unavailable
until a real artifact is pinned. No target rendering occurs in the image build.

The two canonical `services/lumenos-dim/` helpers/config/units are packaged into
`/opt/lumenos/dim` and `/etc`, with default-absent prototype gates, loopback-only
camera input, source heartbeat/fail-bright behavior, bounded stop and no restart
loop. They never gate networking/login. New component receipts are revalidated
against installed bytes and included in image build manifests/checksums.

Mesa input now defaults to the pinned, clone-reachable archive in
`mesa-candidate/prebuilt/`; `LUMENOS_MESA_ARCHIVE` (container builds) and
`--mesa-archive` (direct image builds) remain explicit overrides. Missing/corrupt
input fails before expensive build/publication, not a silent omission or floating
download. No rootfs rebuild, new image hashes, CI dispatch or hardware
qualification is claimed by the offline integration tests.

The console offset remains **measurement pending**, with exact native/portrait
edge rulers and a paired source/on-glass protocol. The bridge's nine-register
override changes timing values after DTS derivation; rotated portrait-left need
not be native-horizontal. No blind DTS/bridge porch patch was applied.

See [managed graphics/dim integration and qualification steps](managed-graphics-image.md)
and [console/panel edge diagnosis](display-edge-diagnosis.md). Kernel/DTS research
is in [kernel/display optimization](lumenos-kernel-display-optimization.md) and
[GC520 follow-up](lumenos-gc520-followup.md). Held lemonshatter SDP/restore files
remain unchanged; no real GUI device-write commands are introduced here.


### Mesa / managed media integration review and remaining gates

The Mesa candidate input is exactly `mesa-26.3.1-nv12-r1.arm64.tar.xz`, 3,853,576 bytes,
SHA-256 `71de3e04dac44500128e1d004bad4f394394c05b18548c71cd9fe9ca5d0ae8ee`.
The approved installer treats it only as data and relocates it to
`/opt/lumenos/mesa/26.3.1-nv12-r1`. All four DSOs retain their original bytes and have no
RPATH/RUNPATH in the audited artifact. Keep the complete associated Mesa data, particularly
`share/drirc.d/00-mesa-defaults.conf`; set the trusted private `DRIRC_CONFIGDIR` along with
`LD_LIBRARY_PATH`, `GBM_BACKENDS_PATH` and the private GLVND vendor JSON. System Debian Mesa,
its loader cache and GLVND dispatcher remain intact. Installing both stacks is deliberate;
do not overwrite a system `.so`, add a global library-path configuration, or export these
settings to unrelated services.

Managed compositor and UI clients remove inherited loader/feature/device overrides **before**
selecting the root-owned profile. This includes all `LD_*`, `ETNA_*` (notably
`ETNA_MESA_DEBUG`), and `DRI_PRIME`, as well as the existing Mesa/EGL/GBM overrides.
Compositor readiness requires fresh child renderer evidence plus all four private DSOs mapped
from the expected paths and matching installed inodes. A unit's timeout/parent PID is not
Weston's PID. Missing/mixed mappings refuse readiness; they do not trigger silent fallback.

The source tree now has an opt-in `/usr/local/sbin/lumenos-media-play --clip FILE` proposal
for the same unprivileged managed session. It consumes an explicit regular H.264/MP4 file,
uses the selected root-owned profile after its own cleanup, and runs the fixed graph:

```
filesrc -> qtdemux -> h264parse -> v4l2slh264dec
  -> video/x-raw(memory:DMABuf),format=DMA_DRM,drm-format=NV12
  -> queue(max-size-buffers=3) -> fpsdisplaysink(text-overlay=false, waylandsink, sync=true)
```

There is no new autoplay service, compositor, profile switch, software decoder, `videoconvert`,
`glupload` or `glvideoflip`. The supplied file is passed using an inherited fd rather than
arbitrary filename text in GStreamer's parser. The helper requires the default-absent,
root-owned `/etc/lumenos/media/enable-player-prototype` marker; generic images reject
that marker, and missing/untrusted marker refuses before session/clip access.
The media helper also refuses a stock/mismatched
profile. It is not a Qt video embedding solution and does not change kiosk-shell framing.
The known nonfatal fullscreen startup assertion in the qualified command remains an explicit
launcher/runtime follow-up, not a claim that the trial was warning-free.

The graph's GStreamer packages must be **required**, not merely inherited from the optional
reference-package intersection. Offline image checks include the player/inspection binaries
and decoder, Wayland sink, parser, demux and FPS plugin ELFs. File presence establishes neither
VPU factory registration nor successful decoding: re-check those in the actual managed target
session. Qt `VideoOutput`/Multimedia is not automatically this verified Hantro path.

The original `/home/mirror/mesa-candidates/...` display-runtime pass does **not** qualify the
relocated `/opt` deployment or this new wrapper automatically. The generic stock profile remains
explicit until a supervised `/opt` managed-session test confirms renderer/version, all four
DSO mappings, live LINEAR NV12 advertisement/import, EOS/presentation intervals and kernel errors.
After that result, promote the explicit default profile through the normal image review; do not
call the stock-default image an already-qualified NV12 default. No profile is promoted by the
offline unit tests. A staged-target link/symbol audit against the final image libraries should
precede that panel test; it is still distinct from EGL/DRM runtime qualification.

Keep the measured baseline on the running legacy CMA128 kernel first. More CMA is an allocation
budget, not free GPU bandwidth. The earlier 30fps trial's **video viewport was 1080x607**, within
a 1080x1920 window, so full-panel video plus Qt at 30/60Hz is still a separate measurement.
Keep rotation owned by the compositor (it can be folded into a draw; actual pass count still
needs measurement), and preserve the YUV-tiler RS_CONFIG fix; do not
ship speculative clock, TS, LINEAR_PE, tiled-NV12 or separate-rotation-pass changes as optimizations.
See `lumenos-gpu-optimization.md` for the ranked proposals and bandwidth-model limitations.

Install policy remains **userdata #9 + personalized boot_b #4**, with a separate env-last
transaction only when provisioning requires one. Preserve an accepted existing env during
reflash. Preserve boot_a #3, super/vendor_a, vbmeta, misc, metadata, presistdata, fbmisc, dtbo,
all GPT structures/GUIDs/gaps/tail, boot0/boot1/keyblob, RPMB, persistent MMC configuration and
fuses. The source kernel Image/DTB/modules must remain a matched set; personalize the final
boot script from the actual target's #9 GUID and hash the final FAT image. This remains a
single ext4-root bootstrap, not immutable A/B OTA. The held lemonshatter restore/SDP/lib/main
files were not changed by this integration review.


## Source-packaged web kiosk image (2026-12-06)

The manual SSH deployment is now represented by the source image builder. The
initial inventory observations (Qt-only builder and unversioned lemonshatter)
are historical; they must not be treated as current implementation gaps. See
[web kiosk composition and qualification](web-kiosk-image.md) and the
[manual inventory](lumenos-manual-deploy-inventory.md). The selected face is the
actual Cog/WPE web UI, with separate loopback HTTP, state, weather and optional
local-model services; the unreleased Qt artifact is not a competing client.
Mandatory runtime/GI packages fail by name, and 35 installed source files are
bound to the component receipt. The managed Weston keeps LCDIF identity-based
selection, tty2, rotate-90 and its GC600 gate. Cog adds bounded registry + HTTP
readiness and drops inherited/ambient capabilities while retaining bwrap.

A complete host build using the already source-built `6.18.60-lumenos-cma256`
Image/DTB/modules passed final staged-root checks, static dependency audit,
mkfs/fsck, compression and release packaging. The root is 3,670,016,000 bytes;
full decompression matched the recorded raw SHA-256. The 172 configured host
contract tests and 26 firstboot fault-injection tests pass. Static systemd
verification of the staged services returned 0 (with an existing unrelated
mirror-buttond/nobody warning). This is one build, not two-build byte identity or
a cold-boot/on-panel qualification of the new image.

Default timezone is America/New_York; firstboot's selected timezone wins because
no launcher exports a fixed TZ. Owner location and house-model endpoint are
configured through `/etc/lumenos/kiosk.conf`, never copied from the live unit.
The kiosk uses `input=native`, so generic boot does not start browser capture or
fetch a model. The native dim/presence prototype markers remain absent. Settings
persistence and native gesture recognition are still unavailable; camera/dim
measurement remains a separate user-watched track.

The installer preparation slice lives in the separate lemonshatter repository
(`install-core`, new host-only IPC module, and frontend report/setup code).
It derives GPT ranges and userdata PARTUUID from regular offline capture bytes,
personalizes validated FAT slots, and leaves device writes unavailable. A real
new release passed host preparation against a synthetic sparse capture, with
independent mtools/CRC checks and unchanged kernel/DTB. This is not board identity
or per-unit firmware qualification. The held lib/restore/SDP/main files are
unchanged; connecting the two host-only IPC commands is an isolated unapplied
registration proposal awaiting explicit sign-off. The device engine, retained
exclusive target claim, per-unit root provisioning/final hash, extent writes and
readback remain separate work. Preserve accepted env on reflash; conditional
pristine env-last is never inferred or executed by the preparer.
