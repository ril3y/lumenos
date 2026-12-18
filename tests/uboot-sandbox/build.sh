#!/usr/bin/env bash
# Build the U-Boot 2020.04 sandbox used by tests/test_ab_uboot_sandbox.py.
#   tests/uboot-sandbox/build.sh DIR      then: LUMENOS_UBOOT_SANDBOX=DIR/src/u-boot
# 2020.04 matches the Mirror's stock U-Boot (2020.04-00004-gfbe316d). Changes from the
# stock sandbox_defconfig, all test-only:
#   - CONFIG_SYS_SDRAM_SIZE 1.5 GiB, so the Mirror's real load addresses are used as-is;
#   - CONFIG_LEGACY_IMAGE_FORMAT=y (the Mirror's U-Boot sources legacy boot.scr images);
#   - host-raw-io.patch: `host read/write` via blk_common_cmd (sandbox mmc stores nothing);
#   - KCFLAGS=-fcommon: 2020.04 predates GCC 10's -fno-common default.
set -euo pipefail
DIR=$(realpath -m "${1:?usage: build.sh DIR}")
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$DIR"
[[ -d "$DIR/src" ]] || git clone -q --depth 1 --branch v2020.04 https://github.com/u-boot/u-boot.git "$DIR/src"
cd "$DIR/src"
[[ "$(git rev-parse HEAD)" == 36fec02b1f90b92cf51ec531564f9284eae27ab4 ]]
git checkout -q -- cmd/host.c include/configs/sandbox.h
git apply "$HERE/host-raw-io.patch"
sed -i 's/#define CONFIG_SYS_SDRAM_SIZE\t\t(128 << 20)/#define CONFIG_SYS_SDRAM_SIZE\t\t(1536UL << 20)/' include/configs/sandbox.h
grep -q '1536UL << 20' include/configs/sandbox.h
make -s sandbox_defconfig
sed -i 's/^# CONFIG_LEGACY_IMAGE_FORMAT is not set/CONFIG_LEGACY_IMAGE_FORMAT=y/' .config
make -s olddefconfig NO_SDL=1
grep -qx 'CONFIG_LEGACY_IMAGE_FORMAT=y' .config
make -s -j"$(nproc)" NO_SDL=1 KCFLAGS=-fcommon
echo "$DIR/src/u-boot"
