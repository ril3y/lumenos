# Image ↔ first-boot audit, 2026-12-09

Scope: source inspection of the image recipe, the manual-deploy inventory and
lemonshatter's actual embedded27-probe implementation. No Mirror access, image
build, publishing, power action or device qualification was performed.

## Gaps and concrete patches

1. **BLE was disabled in the committed kernel.** `kernel/kernel.config` had
   `# CONFIG_BT_LE is not set`; the required fragment did not catch it. Both now
   require `CONFIG_BT_LE=y`, the two source-lock digests are updated, and a
   regression rejects disabled/module settings after configuration merge.
   A rebuilt kernel/image is still needed; no existing binary is relabelled.
2. **Mandatory diagnostic tools were incomplete.** The earlier package patch
   made15 packages and21 executables mandatory (including omitted ethtool).
   This follow-up adds mesa-utils/mesa-utils-bin for eglinfo, evtest from the
   manual inventory, and wireless-regdb. There are now19 packages/23 executable
   checks. The actual regulatory.db and signature must exist in the staged root.
   Package planning, installed architecture/version receipt, staged executables,
   artifact binding and generic packaging all fail on missing evidence.
3. **BT attachment exists, but patch success was overstated.** The DTS uses
   kernel `hci_bcm` serdev on UART1; patch0007 fixes UART clock mux and active-high
   BT_REG_ON. A competing hciattach service should not claim the same UART.
   `mirror-firstboot::optional_bt` extracts the HCD late, after drivers probed,
   and does not reboot/rebind it. Existing `docs/mirror-preflight-readiness.md`
   records build0000 plus Patch-file-not-found while hci0 is UP on ROM firmware.
   The checker rejects that case and current-boot patch/firmware failures. The
   later offline success slice shows build0000 after a real download, so the
   final predicate requires ordered HCD selection, post-load Murata local name
   and final version, plus UP+LE results. **Still open:** compose
   the pinned BT blob into the per-unit root before boot; verify actual successful
   patch-load/version on the new cold boot. Loader/version observation is not cryptographic
   proof of the loaded HCD's bytes; aliases/custom firmware search paths and
   actual post-patch log syntax need native/kernel review.
4. **DSP file presence was not successful programming evidence.** Patch0003's
   void `send_cfg` ignores regmap errors; patch0004 sets `dsp_loaded=true`
   unconditionally after it. Neither that bit, a DT name nor file hash proves all
   writes succeeded. The checker follow-up requires the strict status contract
   below for both amps, in addition to exact per-unit files/bindings and audible
   L/R confirmations. Patch0009 now implements error propagation and truthful status against the
   supplied exact post-series driver; actual C function fault tests and AArch64
   module compilation pass. See kernel/DSP-STATUS.md. Independent driver review,
   complete rebuilt image and watched audio remain open; old kernels without the
   interface still deliberately FAIL.
   Host extraction's actual replay bound is3262 bytes; old D4 docs describe3264
   storage bytes. Use the authenticated extractor's exact replay bytes/pins, never
   expand by2 or substitute generic tables. Compose both before first boot.
5. **Runtime media was absent.** Three authored CC0 fixtures now ship as overlay
   files, with exact pins/license/generator, software decode and regeneration
   tests. The staged-root profile checks the actual files against source, and
   generic packaging requires matching unique producer entries and includes the
   complete corpus/generator in its source bundle. These are synthetic input
   fixtures, **not hardware-qualified outputs**. The portrait clip matches the
   player's input dimensions/color/timing; actual Hantro DMA_DRM metadata,1088
   pitch/crop and player presentation still need watched qualification.
6. **GC520 is intentionally session-gated.** Exact command is
   `runuser -u mirror -- /opt/lumenos/gc520/0.1.0/bin/lumenos-gc520-play --file /usr/share/lumenos/acceptance/fixtures/gc520-portrait-8.h264`.
   Its clean launcher requires real/effective UID1000, root-owned trusted enable
   marker and current compositor PID/start_ticks authorization. This audit
   creates none of those markers and does not weaken the policy. Native GUI
   integration must establish actual selected-session authorization. Checker
   rejects errors, uncertain/partial presentation, user stop and missing software
   compositor restoration. Missing authorization is FAIL, not deferred.
7. **Cold boot and managed image remain unproven.** Manual inventory describes
   the hand-assembled running image. Existing managed source already packages
   Weston/Cog/web/GI/feeders, tmpfiles ownership split, timezone and camhub, but
   that is not proof of startup on this freshly composed image. Native GUI/root
   personalization, firstboot sudo credential transport, release provenance and
   hardware acceptance remain separate gates. Prototype motion/dim services must
   remain unenabled until separately qualified.

## Exact27 rows and probes

Each probe additionally binds fixed UID/CID and before/after boot ID. Secret-like
RF identifiers, raw logs, firmware bytes and camera/audio captures never leave
the probe. Missing tool/blob/fixture/status is FAIL.

| Row | Exact observation / command | Image/source obligation |
|---|---|---|
| identity | DT model, `/sys/devices/soc0/serial_number`, mmcblk2 CID | Correct pinned kernel/DTB and physical unit |
| system | `uname -r`, `/proc/meminfo` CmaTotal, `systemctl --failed --no-legend --no-pager`, current kernel journal | Expected release/CMA, no failed units or GPU/MMU/kernel faults |
| storage | `findmnt -n -o MAJ:MIN /` == mmcblk2p9 dev; p9/p4 index+size; whole sectors; boot0/1 RO | Actual userdata root, personalized boot_b, no imaginary mounted /boot requirement |
| Wi-Fi firmware | Hash/length of brcm/brcmfmac43455-sdio.bin | Exact authenticated per-unit assembly pin |
| Wi-Fi NVRAM | Hash/length of brcm/brcmfmac43455-sdio.txt | Board calibration and board-specific alias |
| Wi-Fi CLM | Hash/length of brcm/brcmfmac43455-sdio.clm_blob | Exact per-unit regulatory data |
| BT firmware | Hash/length of brcm/BCM4345C0.hcd | Present before cold driver probe |
| tweeter DSP | Hash/length of tas5805m_dsp_tweeters.bin | Exact authenticated host composition |
| woofer DSP | Hash/length of tas5805m_dsp_woofers.bin | Same pair/cohort, different role bytes |
| Wi-Fi | brcmfmac binding; all matching base aliases pinned; current-boot brcmfmac preinit firmware-version line; `iw dev wlan0 link`; `ip -4 -o addr show dev wlan0 scope global` | Associated, firmware-version, global IPv4; regulatory.db must be installed; inspect chanspec failures on actual boot |
| Bluetooth | Current-boot BCM version/failure lines; `hciconfig hci0`; `timeout --signal=INT 8 hcitool -i hci0 lescan --duplicates` | Ordered selected-HCD/post-load Murata-name/final-version evidence, UP RUNNING, >0 LE results; CONFIG_BT_LE=y |
| amps | Both3-002c/3-002f tas5805m bindings, `ti,dsp-config-name`, exact per-unit files, `aplay -l`, both strict driver status files | Truthful successful-programming evidence; missing interface FAIL |
| tone-left | `timeout 8 speaker-test -D default -c 2 -t sine -f 440 -s 1 -l 1` | Explicit selected attempt and same-attempt user audible confirmation |
| tone-right | Same with `-s 2` | Same, both channels mandatory |
| microphone | `timeout 8 arecord -q -D default -d 1 -f S16_LE -r 16000 /dev/null` | Existing ALSA/dmic/SAI clocks; no recording retained |
| display | LVDS status; `modetest -M mxsfb -c`; weston.ini rotate-90 |1920x1080@60, connected, portrait |
| kiosk | `systemctl is-active` compositor/web/kiosk | Managed source/services, same-attempt user responsive portrait confirmation |
| GC600 | etnaviv debugfs identity and compositor journal GL renderer | Active GC600 renderer, no software fallback claim |
| GC520 | Exact player invocation above; typed result predicates | Current-session prototype authorization, decoded metadata, all presented and software restored |
| VPU G1 | Hantro38300000 binding; `gst-inspect-1.0 v4l2slh264dec`; `gst-launch-1.0 -e filesrc location=PATH ! h264parse ! v4l2slh264dec ! fakesink sync=false` | Forced hardware decoder, pinned8-frame H264, EOS |
| VPU G2 | Hantro38310000 binding; same with h265parse/v4l2slh265dec | Pinned HEVC, actual G2 registration/format support, EOS |
| camera | ov5640 binding; `media-ctl -p -d /dev/media0`; camhub active; video10 info+15-frame bounded mmap capture to/dev/null | Sensor/camhub/loopback ownership; no video retained |
| button | SNVS poll_ms>0, mirror-buttond socket/service, bounded evdev KEY_PROG1 press then release | Patch0007 DTB+driver pair; user-selected press test; no guessed GPIO |
| backlight | max_brightness100 and current1..100 | Read-only observation |
| PMIC/bridge | PCA9450 and SN65DSI83 bindings; bridge debugfs register0a=85 | PLL locked, no register writes |
| LED | Sole disp-ble-en binding/max1/brightness1 | DISP_BLE_EN is display enable; user illumination confirmation, never blink |
| time | `timedatectl show -p NTPSynchronized --value` == yes | systemd-timesyncd/network, no battery RTC assumed |

eglinfo/evtest are mandatory offline diagnostics matching the manual inventory;
the27 current predicates use compositor renderer logs and direct evdev instead
of executing those two tools. They are not additional unselected hardware probes.

## Exact loaded-evidence contracts

BT current checker requires the ordered current-boot sequence
`BCM4345C0 'brcm/BCM4345C0.hcd' Patch`, then
`BCM4345C0 Murata Type-1MW UART 37.4 MHz BT 5.0`, then
`BCM4345C0 (003.001.025) build NNNN` from hci0. The known board-specific
pinned-HCD alias is also accepted. Build0000 is allowed: the supplied successful
reboot log still reports it after re-initialization. Patch-file-not-found,
firmware/patch errors, timeout/corruption, wrong order/name, selection alone and
later unpatched ROM identity all fail. Current-boot journal, pinned HCD/all base
aliases, controller UP and scan results are all needed. Both the initial unpatched failure and later ordered success are real
offline evidence; build number alone never proves which state applies. GUI evidence returns predicates/counts only.

Patch0009 per-amp read-only sysfs attribute:
`/sys/bus/i2c/devices/3-002c/lumenos_dsp_status` and3-002f equivalent. Exact JSON
keys (duplicate/extra keys and bools masquerading as ints refuse):

```json
{"schema":1,"state":"programmed","firmware":"tas5805m_dsp_tweeters.bin","sha256":"<64 lowercase hex of actual requested bytes>","bytes":3262,"generation":1,"write_error":0}
```

The woofer row names tas5805m_dsp_woofers.bin and its own exact hash. Expected
bytes/hash come from authenticated personalization, not a target-provided pin.
Generation is positive u64. The implementation hashes the actual retained
requested payload, propagate/retain every malformed-table/regmap error, publish
programmed only after preboot/program/control writes all succeed, and invalidate
on any reset/power loss. No fallback/default table may yield programmed for a
requested per-unit filename. Merely exporting today's dsp_loaded bit is forbidden
by this contract. The driver only programs after I2S clocks start, so the GUI may
run selected L/R tones then recheck the final amp status in the same boot. The
user's audible confirmations remain mandatory and do not bless missing status.

## Corpus and validation

Manifest paths are absolute target paths suitable for the checker fixture config.
H264/HEVC VPU clips are128x96; GC520 is1080x1920. All contain8 authored frames at
60fps, limited-range BT601, square pixels, no B frames. Compressed corpus is
<32KiB total. `image/generate-hardware-fixtures.py` records encoder identity and
input hashes and refuses an existing output directory. Regeneration is byte
identical under the recorded encoder. Host ffprobe/ffmpeg tests verify eight
decoded progressive frame durations and dimensions/colorimetry. Raw H264 stream
rate heuristics can say120fps even for the older32-frame corpus; tests instead
verify actual decoded16.667ms frame duration. None of this qualifies target DMA,
VPU throughput, GPU presentation or the selected player's full lifetime.

Final source follow-up: kernel contract15 tests, existing package9/profile12/
corpus3 groups, system packaging21 and actual C programming-model group pass.
Checker follow-up has17 Rust acceptance tests and16 actual embedded-Python
model groups pass. The entire nine-patch series prepares offline; the DSP
module cross-compiles/modposts for AArch64. No full image/kernel build, deployed
probe transport, module loading or hardware run is claimed.
