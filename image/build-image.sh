#!/usr/bin/env bash
# Build a clean, flashable LemonadeMirror image from scratch on a Debian/Ubuntu PC.
# Output in OUT/: mirror-rootfs.img.xz, mirror-boot.img, SHA256SUMS.
#
# Contains no Wi-Fi details, passwords, SSH keys or vendor firmware. Those are added
# at flash time (flash-mirror.sh) or extracted by the mirror itself on first boot.
#
# Needs root, debootstrap, qemu-user-static, dosfstools, e2fsprogs, xz-utils, internet.
# Usage: sudo image/build-image.sh [work-dir] --kernel-dist PATH --gc520-sdk PATH --control-dist PATH
#            --wakeword-models PATH   (or LUMENOS_WAKEWORD_MODELS; see services/lumenos-wakeword/README.md)
#            [--wakeword-runtime DIR] (or LUMENOS_WAKEWORD_RUNTIME; default /var/cache/lumenos/wakeword-runtime,
#                                      must be outside WORK: the verified onnxruntime wheel cache)
# The kernel is always the source-built set (--kernel-dist); there is no prebuilt input.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK_ARG=image-build
if [[ ${1:-} != --* && $# -gt 0 ]]; then WORK_ARG=$1; shift; fi
KERNEL_DIST=
MESA_ARCHIVE=${LUMENOS_MESA_ARCHIVE:-$REPO/mesa-candidate/prebuilt/mesa-26.3.1-nv12-r1.arm64.tar.xz}
GC520_SDK=${LUMENOS_GC520_SDK:-}
CONTROL_DIST=${LUMENOS_CONTROL_DIST:-}
while (( $# )); do
    case "$1" in
        --kernel-dist) KERNEL_DIST="$(realpath -e "${2:?missing kernel dist}")"; shift 2 ;;
        --gc520-sdk) GC520_SDK="$(realpath -e "${2:?missing GC520 SDK}")"; shift 2 ;;
        --control-dist) CONTROL_DIST="$(realpath -e "${2:?missing control helper dist}")"; shift 2 ;;
        --mesa-archive) MESA_ARCHIVE="$(realpath -e "${2:?missing Mesa archive}")"; shift 2 ;;
        --wakeword-models) WAKEWORD_MODELS="$(realpath -e "${2:?missing wakeword models}")"; shift 2 ;;  # wakeword
        --wakeword-runtime) WAKEWORD_RUNTIME="$(realpath -m "${2:?missing wakeword runtime cache}")"; shift 2 ;;  # wakeword
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done
WORK="$(realpath -m "$WORK_ARG")"
ROOT="$WORK/rootfs"
OUT="$WORK/dist"
ROOT_MIB=3500
IMAGE_FLAVOR=${LUMENOS_IMAGE_FLAVOR:-release}
[[ "$IMAGE_FLAVOR" == release || "$IMAGE_FLAVOR" == debug ]] || { echo "LUMENOS_IMAGE_FLAVOR must be release or debug" >&2; exit 2; }
# Repository-relative (rootfs/overlay/...) files a release image never carries.
DEBUG_ONLY_OVERLAY_FILES=(
    etc/lumenos/debug-screenshots
    etc/ssh/sshd_config.d/10-lumenos-debug.conf
    etc/systemd/journald.conf.d/50-lumenos-debug.conf
    etc/systemd/system/lumenos-debug-status.service
    etc/systemd/system/lumenos-debug-status.timer
    usr/local/sbin/lumenos-debug-status
)
BOOT_MIB=64
[[ "$WORK" != / && "$WORK" != "$REPO" && "$REPO" != "$WORK"/* ]] || { echo "unsafe work directory" >&2; exit 2; }
# Source identity before anything is deleted: the overlay is copied from this exact
# commit's git blobs and build-components.json records it. An unreadable gitdir (a
# worktree bind-mounted without its .git, a safe.directory refusal) stops here; there
# is no fallback to working-tree files. A release image needs a clean checkout.
SOURCE_ARGS=(--repo "$REPO")
if [[ "$IMAGE_FLAVOR" == release ]]; then SOURCE_ARGS+=(--require-clean); fi
SOURCE_IDENTITY="$(python3 -I "$REPO/scripts/source-identity.py" "${SOURCE_ARGS[@]}")"
SOURCE_COMMIT="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["commit"])' "$SOURCE_IDENTITY")"
SOURCE_TREE_CLEAN="$(python3 -c 'import json,sys; print(str(json.loads(sys.argv[1])["tree_clean"]).lower())' "$SOURCE_IDENTITY")"
echo "source $SOURCE_COMMIT (clean tree: $SOURCE_TREE_CLEAN, flavor $IMAGE_FLAVOR)"
MESA_INPUT=()
if [[ -n "$MESA_ARCHIVE" ]]; then
    MESA_ARCHIVE="$(realpath -e "$MESA_ARCHIVE")"
    [[ "$MESA_ARCHIVE" != "$WORK" && "$MESA_ARCHIVE" != "$WORK"/* ]] || { echo "Mesa input must be outside destructive image work directory" >&2; exit 2; }
    MESA_INPUT=(--archive "$MESA_ARCHIVE")
fi
[[ -n "$GC520_SDK" ]] || { echo "prepared --gc520-sdk PATH required (offline hash-locked SDK)" >&2; exit 2; }
GC520_SDK="$(realpath -e "$GC520_SDK")"
[[ "$GC520_SDK" != "$WORK" && "$GC520_SDK" != "$WORK"/* ]] || { echo "GC520 SDK must be outside destructive image work" >&2; exit 2; }
python3 -I "$REPO/gc520-runtime/build.py" --sdk "$GC520_SDK" --verify-sdk
[[ -n "$CONTROL_DIST" ]] || { echo "reviewed --control-dist PATH required" >&2; exit 2; }
CONTROL_DIST="$(realpath -e "$CONTROL_DIST")"
[[ "$CONTROL_DIST" != "$WORK" && "$CONTROL_DIST" != "$WORK"/* ]] || { echo "control helper must be outside destructive image work" >&2; exit 2; }
python3 "$REPO/scripts/build-control-helper.py" --verify-dist "$CONTROL_DIST" >/dev/null
# >>> wakeword inputs -- models are not in git: an explicit directory laid out like the
# training tree (models.lock.json "source" paths) is required and hash-verified here, before
# any image work. No default, no partial staging: a build without verified models fails.
WAKEWORD_MODELS=${WAKEWORD_MODELS:-${LUMENOS_WAKEWORD_MODELS:-}}
[[ -n "$WAKEWORD_MODELS" ]] || { echo "wakeword models required: --wakeword-models PATH or LUMENOS_WAKEWORD_MODELS (services/lumenos-wakeword/README.md)" >&2; exit 2; }
WAKEWORD_MODELS="$(realpath -e "$WAKEWORD_MODELS")"
[[ "$WAKEWORD_MODELS" != "$WORK" && "$WAKEWORD_MODELS" != "$WORK"/* ]] || { echo "wakeword models must be outside destructive image work" >&2; exit 2; }
python3 -I "$REPO/image/prepare-wakeword.py" --verify-models --models-source "$WAKEWORD_MODELS" --runtime onnx \
    || { echo "wakeword models at $WAKEWORD_MODELS do not match models.lock.json" >&2; exit 2; }
# The onnx runtime is the locked PyPI wheel (Debian's python3-onnxruntime SIGILLs on the A53).
# Its cache lives OUTSIDE the destructive work directory: step 1 deletes $WORK, and staging
# reads the wheel long after that. Staging re-checks the wheel against the lock byte for byte.
WAKEWORD_RUNTIME=${WAKEWORD_RUNTIME:-${LUMENOS_WAKEWORD_RUNTIME:-/var/cache/lumenos/wakeword-runtime}}
WAKEWORD_RUNTIME="$(realpath -m "$WAKEWORD_RUNTIME")"
[[ "$WAKEWORD_RUNTIME" != / && "$WAKEWORD_RUNTIME" != "$WORK" && "$WAKEWORD_RUNTIME" != "$WORK"/* \
   && "$WORK" != "$WAKEWORD_RUNTIME"/* && "$WAKEWORD_RUNTIME" != "$REPO" && "$WAKEWORD_RUNTIME" != "$REPO"/* ]] \
    || { echo "wakeword runtime cache must be outside the image work directory and the repository" >&2; exit 2; }
python3 -I "$REPO/image/prepare-wakeword.py" --fetch-runtime "$WAKEWORD_RUNTIME" \
    || { echo "wakeword runtime wheel does not match build/locks/wakeword-runtime.json" >&2; exit 2; }
# <<< wakeword inputs
# Fail before debootstrap/image mutation on a missing/unpinned candidate input.
python3 "$REPO/image/prepare-mesa.py" "${MESA_INPUT[@]}" --verify-only
if [[ -n "$KERNEL_DIST" ]]; then
    [[ "$KERNEL_DIST" != "$WORK" && "$KERNEL_DIST" != "$WORK"/* ]] || { echo "kernel dist must be outside image work" >&2; exit 2; }
    KERNEL_PROFILE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["profile"])' "$KERNEL_DIST/kernel-build.json")"
    python3 "$REPO/scripts/check-kernel-build.py" --directory "$KERNEL_DIST" --profile "$KERNEL_PROFILE"
    KVER="$(cat "$KERNEL_DIST/kernelrelease")"
    KERNEL_IMAGE="$KERNEL_DIST/Image"
    KERNEL_DTB="$KERNEL_DIST/imx8mm-mirror.dtb"
else
    echo "source kernel required: --kernel-dist PATH" >&2; exit 2
fi
mapfile -t LOCKED_BUILD < <(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["debian_mirror"]); print(d["security_mirror"]); print(d["source_date_epoch"])' "$REPO/build/locks/userspace.json")
MIRROR=${LOCKED_BUILD[0]}
SECURITY_MIRROR=${LOCKED_BUILD[1]}
export SOURCE_DATE_EPOCH=${LOCKED_BUILD[2]} TZ=UTC LC_ALL=C

[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
for tool in debootstrap qemu-aarch64-static mkfs.ext4 mkfs.vfat mcopy xz python3; do
    command -v "$tool" >/dev/null || { echo "missing tool: $tool"; exit 1; }
done
command -v readelf >/dev/null || command -v aarch64-linux-gnu-readelf >/dev/null || {
    echo 'missing host readelf (native or cross binutils)' >&2; exit 1;
}

cleanup() {
    for m in dev/pts dev proc sys; do
        mountpoint -q "$ROOT/$m" && umount -l "$ROOT/$m"
    done
    mountpoint -q "$WORK/bootmnt" && umount "$WORK/bootmnt"
    return 0
}
trap cleanup EXIT

in_root() { chroot "$ROOT" /usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin \
    DEBIAN_FRONTEND=noninteractive LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH="$SOURCE_DATE_EPOCH" "$@"; }

echo "== 1/7 Debian base"
rm -rf "$WORK"; mkdir -p "$ROOT" "$OUT"
python3 "$REPO/scripts/prepare-userspace.py" --directory "$WORK/locked-inputs"
cp "$WORK/locked-inputs/userspace-inputs.json" "$OUT/"
debootstrap --arch=arm64 --foreign --variant=minbase --include=ca-certificates trixie "$ROOT" "$MIRROR"
install -m 755 "$(command -v qemu-aarch64-static)" "$ROOT/usr/bin/qemu-aarch64-static"
chroot "$ROOT" /debootstrap/debootstrap --second-stage
mount -t proc proc "$ROOT/proc"; mount -t sysfs sys "$ROOT/sys"
mount --bind /dev "$ROOT/dev"; mount --bind /dev/pts "$ROOT/dev/pts"
cp /etc/resolv.conf "$ROOT/etc/resolv.conf"
printf '#!/bin/sh\nexit 101\n' > "$ROOT/usr/sbin/policy-rc.d"; chmod 755 "$ROOT/usr/sbin/policy-rc.d"

echo "== 2/7 packages"
write_sources() {
    cat > "$ROOT/etc/apt/sources.list" <<LIST
deb [check-valid-until=no] $1 trixie main non-free-firmware
deb [check-valid-until=no] $1 trixie-updates main non-free-firmware
deb [check-valid-until=no] $2 trixie-security main non-free-firmware
LIST
}
# Inside the emulated chroot, apt's https method wedged twice in a row on
# 2026-12-24 (100% CPU, no I/O, under qemu-user), while the same fetch works
# natively. Build-time fetches therefore use the same snapshot over http, as the
# builder container already does; apt still verifies the signed InRelease files
# (debian-archive-keyring) and every package hash. The image keeps https.
write_sources "${MIRROR/#https:/http:}" "${SECURITY_MIRROR/#https:/http:}"
# apt's download methods hang under qemu-user inside this chroot (reproduced
# 2026-12-24 over both https and http, with by-hash and pipelining off: the
# http method sits at "Waiting for headers" forever; the same apt 3.0.4 fetch
# runs in 25 s in a native-arm64 container). So every network fetch runs with
# the builder's own native apt pointed at the image root: same sources, same
# keyring (the root's trusted.gpg.d), same signature and hash checks. The
# emulated apt only installs what is already downloaded, with no network.
cat > "$ROOT/etc/apt/apt.conf.d/80lumenos-build-network" <<'CONF'
Acquire::Retries "5";
Acquire::http::Timeout "60";
Acquire::https::Timeout "60";
CONF
# Dir is a prefix, not a chroot: absolute keyring links in the root would
# resolve on the builder. Trust only the root's own keyring bytes, staged as
# regular files, and record their digests.
python3 "$REPO/image/stage-apt-trust.py" --root "$ROOT" --out "$WORK/native-apt-trust" > "$OUT/native-apt-trust.json"
NATIVE_APT=(env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C TZ=UTC DEBIAN_FRONTEND=noninteractive
    apt-get -o Dir="$ROOT" -o Dir::Bin::Methods=/usr/lib/apt/methods
    -o Dir::Etc::TrustedParts="$WORK/native-apt-trust/trusted.gpg.d"
    -o Dir::Etc::Trusted="$WORK/native-apt-trust/trusted.gpg"
    -o Dir::State::status="$ROOT/var/lib/dpkg/status"
    -o APT::Architecture=arm64 -o APT::Architectures::=arm64
    -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache=)
apt_network() {
    local try
    for try in 1 2 3; do
        timeout --kill-after=30 1200 "${NATIVE_APT[@]}" "$@" && return 0
        echo "apt network step failed or timed out (try $try): $*" >&2
    done
    return 1
}
apt_network update
# Reference-only packages may be skipped, but the compositor profile is mandatory.
in_root apt-cache pkgnames > "$WORK/available.txt"
python3 "$REPO/image/check-image-packages.py" plan \
    --reference "$REPO/image/packages.txt" \
    --required "$REPO/image/required-gpu-packages.txt" \
    --required "$REPO/image/required-ui-packages.txt" \
    --required "$REPO/image/required-web-packages.txt" \
    --required "$REPO/image/required-dim-packages.txt" \
    --required "$REPO/image/required-media-packages.txt" \
    --required "$REPO/image/required-gc520-packages.txt" \
    --required "$REPO/image/required-hardware-acceptance-packages.txt" \
    --required "$REPO/image/required-wakeword-packages.txt" \
    --available "$WORK/available.txt" --output "$WORK/install.txt"
mapfile -t INSTALL_PACKAGES < "$WORK/install.txt"
apt_network install -y --download-only --no-install-recommends "${INSTALL_PACKAGES[@]}"
in_root apt-get install -y --no-download --no-install-recommends "${INSTALL_PACKAGES[@]}"
# The source kernel uses upstream cfg80211 signing keys, not Debian's extra key.
in_root update-alternatives --set regulatory.db /lib/firmware/regulatory.db-upstream
in_root dpkg-query -W -f='${binary:Package}\t${db:Status-Abbrev}\t${Version}\t${Architecture}\n' \
    > "$WORK/installed-packages.tsv"
cp "$WORK/installed-packages.tsv" "$OUT/installed-packages.tsv"
python3 "$REPO/image/check-image-packages.py" verify \
    --required "$REPO/image/required-hardware-acceptance-packages.txt" \
    --installed "$WORK/installed-packages.tsv" --architecture arm64 \
    --manifest "$OUT/image-hardware-acceptance-packages.json"
python3 "$REPO/image/check-image-packages.py" verify \
    --required "$REPO/image/required-gpu-packages.txt" \
    --installed "$WORK/installed-packages.tsv" \
    --architecture arm64 --manifest "$OUT/image-gpu-packages.json"
python3 "$REPO/image/check-image-packages.py" verify \
    --required "$REPO/image/required-ui-packages.txt" \
    --installed "$WORK/installed-packages.tsv" \
    --architecture arm64 --manifest "$OUT/image-ui-packages.json"
python3 "$REPO/image/check-image-packages.py" verify \
    --required "$REPO/image/required-web-packages.txt" \
    --installed "$WORK/installed-packages.tsv" \
    --architecture arm64 --manifest "$OUT/image-web-packages.json"

echo "== 3/7 kernel modules"
mkdir -p "$ROOT/lib/modules"
if [[ -n "$KERNEL_DIST" ]]; then
    cp -a --no-preserve=ownership "$KERNEL_DIST/modules/lib/modules/." "$ROOT/lib/modules/"
    cp "$KERNEL_DIST/kernel-build.json" "$KERNEL_DIST/kernel-checks.json" "$OUT/"
fi
rm -f "$ROOT/lib/modules/$KVER/build" "$ROOT/lib/modules/$KVER/source"
in_root depmod -a "$KVER"

echo "== 4/7 LemonadeMirror files and services"
# System files must not inherit the checkout user's UID (mirror is normally
# UID1000 in the image). In particular the compositor has privileged VT hooks.
# Committed git blobs only; a release image omits the DEBUG-only files (the same set
# check-image-profile.py DEBUG_ONLY_FILES refuses in a release root).
OVERLAY_EXCLUDES=()
if [[ "$IMAGE_FLAVOR" == release ]]; then
    for debug_file in "${DEBUG_ONLY_OVERLAY_FILES[@]}"; do OVERLAY_EXCLUDES+=(--exclude "$debug_file"); done
fi
python3 -I "$REPO/image/copy-overlay.py" --root "$ROOT" --commit "$SOURCE_COMMIT" "${OVERLAY_EXCLUDES[@]}"
python3 "$REPO/image/prepare-mesa.py" "${MESA_INPUT[@]}" --root "$ROOT" --receipt "$OUT/mesa-component.json"
python3 -I "$REPO/gc520-runtime/build.py" --sdk "$GC520_SDK" --directory "$WORK/gc520-product"
python3 -I "$REPO/image/prepare-gc520.py" --root "$ROOT" --dist "$WORK/gc520-product" --receipt "$OUT/gc520-component.json"
cp "$WORK/gc520-product/gc520-tests-0.1.0.tar.xz" "$OUT/gc520-tests-0.1.0.tar.xz"

python3 "$REPO/image/prepare-dim.py" --root "$ROOT" --receipt "$OUT/dim-component.json"
python3 -I "$REPO/image/prepare-button.py" --root "$ROOT" --receipt "$OUT/button-component.json"
if [[ -n "$KERNEL_DIST" ]]; then
    # The reboot module follows the kernel; the userland button helper was rebuilt above.
    install -m 644 "$KERNEL_DIST/modules/lib/modules/$KVER/extra/mirror_reset_now.ko" \
        "$ROOT/usr/local/lib/mirror-reboot/mirror_reset_now.ko"
fi
chmod 755 "$ROOT" "$ROOT/usr" "$ROOT/usr/local" "$ROOT/usr/local/sbin" \
    "$ROOT/etc" "$ROOT/etc/systemd" "$ROOT/etc/systemd/system" \
    "$ROOT/etc/lumenos" \
    "$ROOT/etc/xdg" "$ROOT/etc/xdg/weston" "$ROOT/etc/tmpfiles.d" \
    "$ROOT/etc/modprobe.d" "$ROOT/etc/wireplumber" \
    "$ROOT/etc/wireplumber/wireplumber.conf.d" \
    "$ROOT/usr/share" "$ROOT/usr/share/lumenos" \
    "$ROOT/usr/share/lumenos/acceptance" "$ROOT/usr/share/lumenos/acceptance/fixtures"
chmod 755 "$ROOT"/usr/local/sbin/* "$ROOT"/usr/local/bin/*
chmod 644 "$ROOT/etc/xdg/weston/weston.ini" \
    "$ROOT/etc/lumenos/graphics-profile" \
    "$ROOT/etc/systemd/system/lumenos-compositor.service" \
    "$ROOT/etc/systemd/system/lumenos-lightsensor.service" \
    "$ROOT/etc/systemd/system/lumenos-ui.service" \
    "$ROOT/etc/tmpfiles.d/lumenos-sensors.conf" \
    "$ROOT/etc/modprobe.d/lumenos-caam.conf" \
    "$ROOT/etc/wireplumber/wireplumber.conf.d/51-lumenos-tas5806.conf" \
    "$ROOT/usr/share/lumenos/acceptance/fixtures/"*
cat > "$ROOT/etc/fstab" <<FSTAB
LABEL=MIRRORROOT  /     ext4   defaults,noatime  0 1
tmpfs             /tmp  tmpfs  defaults,nosuid,nodev,mode=1777  0 0
FSTAB
echo mirror > "$ROOT/etc/hostname"
printf '127.0.0.1\tlocalhost\n127.0.1.1\tmirror\n::1\t\tlocalhost ip6-localhost ip6-loopback\n' > "$ROOT/etc/hosts"
sed -i -E '0,/^#?Name *=.*/s//Name = Lemonade Mirror/' "$ROOT/etc/bluetooth/main.conf"
mkdir -p "$ROOT/etc/ssh/sshd_config.d"
echo 'PermitRootLogin no' > "$ROOT/etc/ssh/sshd_config.d/10-mirror.conf"
in_root useradd -m -s /bin/bash -G sudo,input,video,audio,render mirror
in_root passwd -l mirror
in_root passwd -l root
python3 "$REPO/image/prepare-web-kiosk.py" --root "$ROOT" --receipt "$OUT/web-component.json"
python3 "$REPO/image/prepare-control.py" --root "$ROOT" --helper-dist "$CONTROL_DIST" --receipt "$OUT/control-component.json"
python3 "$REPO/image/prepare-indicator-atlas.py" --root "$ROOT"
in_root systemd-sysusers /usr/lib/sysusers.d/lumenos-control.conf /usr/lib/sysusers.d/lumenos-web.conf
# >>> wakeword stage -- installed but OFF: no /etc/lumenos/wakeword.json, no enable marker,
# unit not enabled, microphone gate (control's privacy drop-in) absent = deny. Enabling it
# without control's protected indicator adapter fails closed (daemon exits 3, mic unopened).
python3 -I "$REPO/image/prepare-wakeword.py" --root "$ROOT" --models-source "$WAKEWORD_MODELS" --runtime onnx \
    --runtime-wheels "$WAKEWORD_RUNTIME" --receipt "$OUT/wakeword-component.json"
in_root systemd-sysusers /usr/lib/sysusers.d/lumenos-wakeword.conf
python3 "$REPO/image/check-image-packages.py" verify \
    --required "$REPO/image/required-wakeword-packages.txt" \
    --installed "$WORK/installed-packages.tsv" \
    --architecture arm64 --manifest "$OUT/image-wakeword-packages.json"
# <<< wakeword stage
# Visible-console profile (codex panel-scope, 2026-12-05): a login prompt on the LVDS
# panel for the first on-device test. getty@tty1 on the DRM framebuffer console; and
# screen-off.service is MASKED (not enabled) so it cannot blank the backlight at boot.
# No DTB/kernel change; no dependency on firstboot/NM/ssh. Boot-arg side (console=tty0,
# fbcon=rotate:3, consoleblank=0) is added at flash-time boot.scr personalization.
# Camera/presence services (camhub, lightsensor, motion, dim, presence-cam) and wakeword
# are NOT enabled: they start only when the owner chooses Manual/Automatic in Services
# (registry default "off"); camhub is pulled in on demand by its consumers' Wants=.
in_root systemctl enable mirror-firstboot.service mirror-firstboot-optional.service \
    getty@tty1.service lumenos-compositor.service \
    lumenos-page-accounts.service lumenos-web.socket lumenos-web.service lumenos-kiosk.service lumenos-ui-state.service \
    lumenos-conditions.service lumenos-brief.service \
    mirror-buttond.service bluetooth.service ssh.service NetworkManager.service \
    systemd-timesyncd.service serial-getty@ttymxc1.service
# screen-off.service ships as a REGULAR unit file in the overlay's /etc. `systemctl mask`
# puts a /dev/null symlink at that same path and would fail "already exists" on the
# regular file, aborting under set -e. Remove the staged-root copy first, then mask so
# nothing can start it by name (it is also absent from the enable list above).
rm -f "$ROOT/etc/systemd/system/screen-off.service"
in_root systemctl mask systemd-backlight@backlight:backlight.service getty@ttymxc1.service getty@tty2.service \
    screen-off.service

# The web UI comes from its own repo as a pinned, verified release (the same
# verification the on-device updater uses). LUMENOS_UI_CACHE may hold the two
# pinned files for an offline build; otherwise they are fetched over HTTPS.
python3 "$REPO/image/prepare-ui-release.py" --lock "$REPO/build/locks/lumenos-ui.json" \
    --root "$ROOT" --receipt "$OUT/ui-component.json" ${LUMENOS_UI_CACHE:+--cache "$LUMENOS_UI_CACHE"}
in_root systemctl enable lumenos-update.timer lumenos-update-recover.service
# GC520 video on by default, with the Hantro player as fallback (all-or-nothing,
# checked by check-image-profile.py media_activation). The markers come from the
# overlay; set their modes explicitly because the overlay copy keeps checkout modes.
chmod 755 "$ROOT/etc/lumenos/gc520" "$ROOT/etc/lumenos/media"
chmod 644 "$ROOT/etc/lumenos/gc520/enable-player-prototype" "$ROOT/etc/lumenos/media/enable-player-prototype"
in_root systemctl enable lumenos-gc520-session.service lumenos-media.service
echo "UI $(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$OUT/ui-component.json") installed; updater timer enabled"

echo "== 5/7 OpenCV environment"
in_root python3 -m venv /opt/mirror-cv
mkdir -p "$ROOT/opt/locked-wheels"
cp "$WORK/locked-inputs/wheels/"* "$ROOT/opt/locked-wheels/"
in_root /opt/mirror-cv/bin/pip install --no-cache-dir --no-index --no-compile \
    --only-binary=:all: --require-hashes --find-links=/opt/locked-wheels \
    -r /opt/locked-wheels/requirements.txt
in_root /opt/mirror-cv/bin/pip check
rm -rf "$ROOT/opt/locked-wheels"

echo "== 6/7 scrub"
in_root apt-get clean
write_sources "$MIRROR" "$SECURITY_MIRROR"
rm -f "$ROOT/etc/apt/apt.conf.d/80lumenos-build-network"
rm -rf "$ROOT"/var/lib/apt/lists/* "$ROOT"/var/log/* "$ROOT"/tmp/* "$ROOT"/var/tmp/* \
    "$ROOT"/root/.cache "$ROOT"/root/.bash_history "$ROOT"/usr/sbin/policy-rc.d \
    "$ROOT"/etc/ssh/ssh_host_* "$ROOT"/usr/bin/qemu-aarch64-static "$ROOT"/debootstrap
rm -f "$ROOT/var/cache/ldconfig/aux-cache"
rm -rf "$ROOT"/var/cache/fontconfig/* "$ROOT"/var/cache/man/*
if [[ -d "$ROOT/usr/share/fonts" ]]; then find "$ROOT/usr/share/fonts" -name .uuid -type f -delete; fi
find "$ROOT/opt/mirror-cv" -name __pycache__ -type d -prune -exec rm -rf {} +
: > "$ROOT/etc/machine-id"
rm -f "$ROOT/var/lib/systemd/random-seed"
rm -f "$ROOT/var/lib/dbus/machine-id" "$ROOT/etc/resolv.conf"
ln -s /run/NetworkManager/resolv.conf "$ROOT/etc/resolv.conf"
cleanup

echo "== 7/7 images"
python3 -I "$REPO/image/audit-mesa-dependencies.py" --root "$ROOT" \
    --report "$OUT/mesa-static-dependencies.json"
python3 "$REPO/scripts/normalize-image-metadata.py" --root "$ROOT" --epoch "$SOURCE_DATE_EPOCH"
python3 -I "$REPO/image/check-image-packages.py" verify \
    --required "$REPO/image/required-gc520-packages.txt" --installed "$OUT/installed-packages.tsv" \
    --architecture arm64 --manifest "$OUT/image-gc520-packages.json"
python3 -I "$REPO/image/audit-gc520-dependencies.py" --root "$ROOT" \
    --receipt "$OUT/gc520-component.json" --report "$OUT/gc520-static-dependencies.json"
# HEAD must not have moved (and a release checkout must still be clean) at receipt time.
python3 -I "$REPO/scripts/source-identity.py" "${SOURCE_ARGS[@]}" --expect-commit "$SOURCE_COMMIT" >/dev/null
python3 "$REPO/image/check-image-profile.py" root --root "$ROOT" \
    --kernel-release "$KVER" --packages "$OUT/image-gpu-packages.json" \
    --hardware-packages "$OUT/image-hardware-acceptance-packages.json" \
    --image "$KERNEL_IMAGE" --dtb "$KERNEL_DTB" \
    --ui-component "$OUT/ui-component.json" --ui-packages "$OUT/image-ui-packages.json" \
    --gc520-component "$OUT/gc520-component.json" --gc520-dependencies "$OUT/gc520-static-dependencies.json" \
    --gc520-packages "$OUT/image-gc520-packages.json" \
    --mesa-component "$OUT/mesa-component.json" \
    --mesa-dependencies "$OUT/mesa-static-dependencies.json" \
    --dim-component "$OUT/dim-component.json" \
    --web-component "$OUT/web-component.json" --web-packages "$OUT/image-web-packages.json" \
    --flavor "$IMAGE_FLAVOR" --source-commit "$SOURCE_COMMIT" --source-tree-clean "$SOURCE_TREE_CLEAN" \
    --wakeword-component "$OUT/wakeword-component.json" \
    --manifest "$OUT/build-components.json"
truncate -s ${ROOT_MIB}M "$OUT/mirror-rootfs.img"
find "$ROOT" -xdev -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" mkfs.ext4 -q -F -L MIRRORROOT -b 4096 \
    -U 18ed1782-12a9-4599-a86d-18315bec25f8 \
    -E lazy_itable_init=0,lazy_journal_init=0,hash_seed=18ed1782-12a9-4599-a86d-18315bec25f8 \
    -d "$ROOT" "$OUT/mirror-rootfs.img"
e2fsck -fn "$OUT/mirror-rootfs.img"
python3 -I "$REPO/image/rootfs-receipt.py" --image "$OUT/mirror-rootfs.img" --output "$OUT/rootfs-layout.json"

truncate -s ${BOOT_MIB}M "$OUT/mirror-boot.img"
mkfs.vfat --invariant -F 16 -n MIRRORBOOT "$OUT/mirror-boot.img" >/dev/null
mkdir -p "$WORK/bootmnt"
# Reserved slots: the flash tool overwrites these bytes in place with the unit's values.
# boot.scr: 8192 bytes, room for the A/B script (image/ab/make-boot-script.py) as well as
# the legacy one; check-image-profile.py BOOT_SCRIPT_SLOT_BYTES checks the result.
python3 -c "import sys;sys.stdout.buffer.write(b'@@MIRROR_BOOTSCR_SLOT@@'.ljust(8192,b'\n'))" > "$WORK/bootmnt/boot.scr"
python3 -c "import sys;sys.stdout.buffer.write(b'@@MIRROR_CONFIG_SLOT@@'.ljust(4096,b'\n'))" > "$WORK/bootmnt/mirror-config.txt"
cp "$KERNEL_DTB" "$KERNEL_IMAGE" "$WORK/bootmnt/"
touch -d "@$SOURCE_DATE_EPOCH" "$WORK/bootmnt/"*
mcopy -m -i "$OUT/mirror-boot.img" "$WORK/bootmnt/boot.scr" \
    "$WORK/bootmnt/mirror-config.txt" "$WORK/bootmnt/imx8mm-mirror.dtb" \
    "$WORK/bootmnt/Image" ::/
python3 "$REPO/scripts/normalize-image-metadata.py" --boot-image "$OUT/mirror-boot.img" --epoch "$SOURCE_DATE_EPOCH"
python3 -I "$REPO/image/check-image-profile.py" boot --image "$OUT/mirror-boot.img"

( cd "$OUT"; sha256sum mirror-rootfs.img mirror-boot.img > SHA256SUMS.raw
  xz -T1 -6 mirror-rootfs.img )
python3 "$REPO/image/check-image-profile.py" artifacts --directory "$OUT"
( cd "$OUT"; sha256sum mirror-rootfs.img.xz mirror-boot.img \
    build-components.json image-gpu-packages.json artifact-manifest.json \
    userspace-inputs.json installed-packages.tsv > SHA256SUMS.files
  sha256sum image-hardware-acceptance-packages.json >> SHA256SUMS.files
  sha256sum ui-component.json image-ui-packages.json mesa-component.json \
    mesa-static-dependencies.json dim-component.json web-component.json image-web-packages.json rootfs-layout.json >> SHA256SUMS.files
  sha256sum gc520-component.json gc520-static-dependencies.json image-gc520-packages.json gc520-tests-0.1.0.tar.xz >> SHA256SUMS.files
  # >>> wakeword sums
  sha256sum wakeword-component.json image-wakeword-packages.json >> SHA256SUMS.files
  # <<< wakeword sums
  if [[ -n "$KERNEL_DIST" ]]; then sha256sum kernel-build.json kernel-checks.json >> SHA256SUMS.files; fi )
du -h "$OUT"/*
echo "image ready: $OUT"
