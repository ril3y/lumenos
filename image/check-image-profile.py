#!/usr/bin/env python3
"""Inspect regular files in a staged arm64 image. Never run target code or a GPU."""
import argparse
import configparser
import hashlib
import importlib.util
import json
import os
import re
from pathlib import Path, PurePosixPath
import stat
import struct
import sys

_mesa_spec=importlib.util.spec_from_file_location('mesa_image_policy',Path(__file__).with_name('prepare-mesa.py'))
MESA_POLICY=importlib.util.module_from_spec(_mesa_spec);_mesa_spec.loader.exec_module(MESA_POLICY)
_atlas_spec=importlib.util.spec_from_file_location('profile_indicator_atlas',Path(__file__).with_name('prepare-indicator-atlas.py'))
ATLAS_POLICY=importlib.util.module_from_spec(_atlas_spec);_atlas_spec.loader.exec_module(ATLAS_POLICY)

GPU_FILES = (
    "usr/bin/weston",
    "usr/lib/aarch64-linux-gnu/libweston-14/drm-backend.so",
    "usr/lib/aarch64-linux-gnu/libweston-14/gl-renderer.so",
    "usr/lib/aarch64-linux-gnu/weston/kiosk-shell.so",
    "usr/lib/aarch64-linux-gnu/libEGL.so.1",
    "usr/lib/aarch64-linux-gnu/libEGL_mesa.so.0",
    "usr/lib/aarch64-linux-gnu/libgbm.so.1",
    "usr/lib/aarch64-linux-gnu/libGLESv2.so.2",
    "usr/lib/aarch64-linux-gnu/libdrm_etnaviv.so.1",
    "usr/lib/aarch64-linux-gnu/dri/etnaviv_dri.so",
    "usr/lib/aarch64-linux-gnu/dri/mxsfb-drm_dri.so",
)
AUDIO_MODULES = (
    "kernel/sound/soc/codecs/snd-soc-tas5805m.ko",
    "kernel/sound/soc/codecs/snd-soc-dmic.ko",
    "kernel/sound/soc/fsl/snd-soc-imx-card.ko",
    "kernel/sound/soc/fsl/snd-soc-fsl-sai.ko",
    "kernel/drivers/dma/imx-sdma.ko",
)
NO_GENERIC_FIRMWARE = (
    "lib/firmware/tas5805m_dsp_tweeters.bin", "lib/firmware/tas5805m_dsp_woofers.bin",
    "lib/firmware/brcm/brcmfmac43455-sdio.bin", "lib/firmware/brcm/brcmfmac43455-sdio.clm_blob",
    "lib/firmware/brcm/brcmfmac43455-sdio.txt",
    "lib/firmware/brcm/brcmfmac43455-sdio.lululemon,mirror-v1.1.txt",
    "lib/firmware/brcm/BCM4345C0.hcd",
)
RUNTIME_FILES = (
    "etc/xdg/weston/weston.ini", "etc/systemd/system/lumenos-compositor.service",
    "usr/local/sbin/mirror-compositor",
    "etc/systemd/system/lumenos-lightsensor.service",
    "usr/local/sbin/lumenos-lightsensor",
    "etc/tmpfiles.d/lumenos-sensors.conf",
    "etc/systemd/system/lumenos-ui.service", "usr/local/sbin/lumenos-ui-launch",
    "etc/lumenos/graphics-profile", "usr/local/sbin/lumenos-graphics-profile",
    "usr/local/sbin/lumenos-graphics-fallback", "etc/systemd/system/lumenos-graphics-fallback.service",
    "opt/lumenos/dim/lumenos-dim.py", "opt/lumenos/dim/lumenos-presence-cam.py",
    "etc/lumenos/dim.conf", "etc/systemd/system/lumenos-dim.service",
    "etc/systemd/system/lumenos-presence-cam.service",
    "usr/local/sbin/lumenos-media-play",
    "usr/share/lumenos/acceptance/fixtures/manifest.json",
    "usr/share/lumenos/acceptance/fixtures/LICENSE.txt",
    "usr/share/lumenos/acceptance/fixtures/vpu-g1-8.h264",
    "usr/share/lumenos/acceptance/fixtures/vpu-g2-8.hevc",
    "usr/share/lumenos/acceptance/fixtures/gc520-portrait-8.h264",
    "etc/modprobe.d/lumenos-caam.conf",
    "etc/wireplumber/wireplumber.conf.d/51-lumenos-tas5806.conf",
    "etc/pipewire/client.conf.d/60-lumenos-woofers.conf",
    "etc/pipewire/client-rt.conf.d/60-lumenos-woofers.conf",
    "etc/pipewire/pipewire-pulse.conf.d/60-lumenos-woofers.conf",
    "usr/local/sbin/mirror-firstboot",
    "usr/local/lib/lumenos-update/os_delta.py",
)
# File presence/ELF checks only: these do not prove VPU registration or playback.
MEDIA_ELF_FILES = (
    "usr/bin/gst-launch-1.0", "usr/bin/gst-inspect-1.0",
    "usr/lib/aarch64-linux-gnu/gstreamer-1.0/libgstv4l2codecs.so",
    "usr/lib/aarch64-linux-gnu/gstreamer-1.0/libgstwaylandsink.so",
    "usr/lib/aarch64-linux-gnu/gstreamer-1.0/libgstvideoparsersbad.so",
    "usr/lib/aarch64-linux-gnu/gstreamer-1.0/libgstisomp4.so",
    "usr/lib/aarch64-linux-gnu/gstreamer-1.0/libgstdebugutilsbad.so",
)
UI_ELF_FILES = (
    "usr/lib/aarch64-linux-gnu/libQt6Core.so.6",
    "usr/lib/aarch64-linux-gnu/libQt6Gui.so.6",
    "usr/lib/aarch64-linux-gnu/libQt6Qml.so.6",
    "usr/lib/aarch64-linux-gnu/libQt6Quick.so.6",
    "usr/lib/aarch64-linux-gnu/libQt6OpenGL.so.6",
    "usr/lib/aarch64-linux-gnu/libQt6Multimedia.so.6",
    "usr/lib/aarch64-linux-gnu/qt6/plugins/platforms/libqwayland-egl.so",
    "usr/lib/aarch64-linux-gnu/qt6/plugins/imageformats/libqsvg.so",
    "usr/lib/aarch64-linux-gnu/qt6/qml/QtQuick/Shapes/libqmlshapesplugin.so",
    "usr/lib/aarch64-linux-gnu/qt6/plugins/multimedia/libffmpegmediaplugin.so",
)


def image_path(root, name):
    """Resolve symlinks using IMAGE-root semantics, including absolute links."""
    root = Path(root).resolve(strict=True)
    pending = list(PurePosixPath(name).parts)
    if not pending or pending[0] == "/":
        raise ValueError(f"expected image-relative path: {name}")
    done, links = [], 0
    while pending:
        part = pending.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            if not done:
                raise ValueError(f"image path escapes root: {name}")
            done.pop()
            continue
        current = root.joinpath(*done, part)
        mode = current.lstat().st_mode
        if stat.S_ISLNK(mode):
            links += 1
            if links > 40:
                raise ValueError(f"symlink loop: {name}")
            target = PurePosixPath(os.readlink(current))
            if target.is_absolute():
                done = []
                target = PurePosixPath(*target.parts[1:])
            pending = list(target.parts) + pending
        else:
            done.append(part)
    return root.joinpath(*done)


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def file_record(root, name, elf=False, allow_empty=False):
    """allow_empty only for files whose exact (possibly zero) length a component validator has
    already bound to a lock, e.g. empty __init__.py members of the vendored onnxruntime wheel."""
    path = image_path(root, name)
    if not stat.S_ISREG(path.stat().st_mode) or (path.stat().st_size == 0 and not allow_empty):
        raise ValueError(f"missing/empty regular image component: {name}")
    if elf:
        with path.open("rb") as stream:
            header = stream.read(20)
        if len(header) != 20 or header[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<H", header, 18)[0] != 183:
            raise ValueError(f"component is not little-endian ELF64 AArch64: {name}")
    return {"path": name, "resolved": str(path.relative_to(Path(root).resolve())),
            "bytes": path.stat().st_size, "sha256": digest(path)}



# Reserved FAT files the installer overwrites in place (lemonshatter, image/flash-mirror.py).
# boot.scr holds the A/B script (image/ab/make-boot-script.py, ~5.7 KB) or the legacy one.
BOOT_SCRIPT_SLOT_BYTES = 8192
BOOT_SCRIPT_MARKER = b"@@MIRROR_BOOTSCR_SLOT@@"
CONFIG_SLOT_BYTES = 4096
CONFIG_MARKER = b"@@MIRROR_CONFIG_SLOT@@"


def reserved_boot_files(data):
    """{8.3 name: (offset, length)} for contiguous root-directory files of a FAT16 image."""
    if len(data) < 512 or data[510:512] != b"\x55\xaa":
        raise ValueError("boot image is not a FAT volume")
    sector, per_cluster, reserved, fats, entries, sectors_per_fat = struct.unpack_from("<HBHBHxxxH", data, 11)
    if sector != 512 or per_cluster == 0 or fats == 0 or entries == 0 or sectors_per_fat == 0:
        raise ValueError("boot image has an unsupported FAT geometry")
    fat_at, root_at = reserved * sector, (reserved + fats * sectors_per_fat) * sector
    data_at, cluster_bytes = root_at + entries * 32, per_cluster * sector
    found = {}
    for at in range(root_at, root_at + entries * 32, 32):
        entry = data[at:at + 32]
        if entry[0] == 0:
            break
        if entry[0] == 0xE5 or entry[11] & 0x08 or entry[11] == 0x0F or entry[11] & 0x10:
            continue
        name = entry[:8].decode("ascii", "replace").rstrip() + "." + entry[8:11].decode("ascii", "replace").rstrip()
        first, length = struct.unpack_from("<H", entry, 26)[0], struct.unpack_from("<I", entry, 28)[0]
        clusters = max(1, -(-length // cluster_bytes))
        for i in range(clusters):
            nxt = struct.unpack_from("<H", data, fat_at + (first + i) * 2)[0]
            if (nxt < 0xFFF8) if i + 1 == clusters else (nxt != first + i + 1):
                found[name] = (None, length)
                break
        else:
            found[name] = (data_at + (first - 2) * cluster_bytes, length)
    return found


def check_boot_image(path):
    """The generic boot image reserves exactly the slots the installer patches."""
    data = Path(path).read_bytes()
    files = reserved_boot_files(data)
    for name, marker, size in (("BOOT.SCR", BOOT_SCRIPT_MARKER, BOOT_SCRIPT_SLOT_BYTES),
                               (None, CONFIG_MARKER, CONFIG_SLOT_BYTES)):
        if data.count(marker) != 1:
            raise ValueError(f"boot image must hold exactly one {marker.decode()}")
        at = data.index(marker)
        if data[at + len(marker):at + size] != b"\n" * (size - len(marker)):
            raise ValueError(f"{marker.decode()} slot is not {size} reserved bytes")
        if name is not None:
            if files.get(name) != (at, size):
                raise ValueError(f"{name} must be one contiguous {size}-byte file holding its marker, got {files.get(name)}")
        elif (at, size) not in files.values():
            raise ValueError(f"{marker.decode()} is not one contiguous {size}-byte file")
    return {"boot_script_slot_bytes": BOOT_SCRIPT_SLOT_BYTES, "config_slot_bytes": CONFIG_SLOT_BYTES}


# DEBUG-only overlay files (image/build-image.sh DEBUG_ONLY_OVERLAY_FILES, passed to copy-overlay.py --exclude): never in a release root.
DEBUG_ONLY_FILES = ("etc/lumenos/debug-screenshots", "etc/ssh/sshd_config.d/10-lumenos-debug.conf",
                    "etc/systemd/journald.conf.d/50-lumenos-debug.conf",
                    "etc/systemd/system/lumenos-debug-status.service",
                    "etc/systemd/system/lumenos-debug-status.timer", "usr/local/sbin/lumenos-debug-status")
# Retired components (2026-12-22: lumenos-motion was replaced by lumenos-presence-cam, "Motion & presence").
RETIRED_FILES = ("etc/systemd/system/lumenos-motion.service", "usr/local/sbin/lumenos-motion",
                 "usr/share/lumenos/services/motion.json")
# Owner-controlled in Services (registry default off): no boot links in a generic image.
DEFAULT_OFF_UNITS = ("camhub.service", "lumenos-lightsensor.service", "lumenos-motion.service",
                     "lumenos-dim.service", "lumenos-presence-cam.service", "lumenos-wakeword.service")
MEDIA_MARKERS = ("etc/lumenos/gc520/enable-player-prototype", "etc/lumenos/media/enable-player-prototype")
MEDIA_WIRING = {
    "usr/local/sbin/lumenos-gc520-session": 0o755,
    "usr/local/sbin/lumenos-media": 0o755,
    "usr/local/lib/lumenos-media/stage_run.py": 0o644,
    "etc/systemd/system/lumenos-gc520-session.service": 0o644,
    "etc/systemd/system/lumenos-media.service": 0o644,
    "etc/systemd/system/lumenos-media-localstop.socket": 0o644,
    "etc/lumenos/media/assets.json": 0o644,
}
MEDIA_WANTS = ("etc/systemd/system/lumenos-compositor.service.wants/lumenos-gc520-session.service",
               "etc/systemd/system/lumenos-compositor.service.wants/lumenos-media.service")


def media_activation(root, owner=0):
    """GC520 default-on is all-or-nothing: markers, controller, manager, registry, wiring.

    Inactive (no markers) is accepted. Any partial activation is refused, so an
    image can never claim GC520 by default without the Hantro fallback and the
    per-boot session controller that the player requires.
    """
    present = [m for m in MEDIA_MARKERS if os.path.lexists(root / m)]
    if not present:
        return {"gc520_default": False, "state": "inactive"}
    if len(present) != len(MEDIA_MARKERS):
        raise ValueError("GC520 default requires both the GC520 and the fallback enable markers")
    for marker in MEDIA_MARKERS:
        path = image_path(root, marker)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or stat.S_IMODE(info.st_mode) != 0o644 \
                or path.read_bytes() != b"enabled\n":
            raise ValueError("media enable marker must be root-owned 0644 'enabled\\n': " + marker)
    for name, mode in MEDIA_WIRING.items():
        try:
            path = image_path(root, name)
            info = path.lstat()
        except FileNotFoundError:
            raise ValueError("GC520 default wiring missing or wrong mode: " + name) from None
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or stat.S_IMODE(info.st_mode) != mode:
            raise ValueError("GC520 default wiring missing or wrong mode: " + name)
    for link in MEDIA_WANTS:
        path = root / link
        if not path.is_symlink() or os.readlink(path) != "/etc/systemd/system/" + Path(link).name:
            raise ValueError("GC520 default unit is not enabled: " + Path(link).name)
    registry = json.loads(image_path(root, "etc/lumenos/media/assets.json").read_text())
    if registry.get("schema") != 1 or not isinstance(registry.get("assets"), dict):
        raise ValueError("media registry is malformed")
    for asset_id, entry in registry["assets"].items():
        for clip in entry.values() if isinstance(entry, dict) else ():
            try:
                info = image_path(root, str(clip).lstrip("/")).lstat()
            except (FileNotFoundError, ValueError):
                raise ValueError("registered media asset missing from image: " + asset_id) from None
            if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or stat.S_IMODE(info.st_mode) & 0o022:
                raise ValueError("registered media asset must be a root-owned regular file: " + asset_id)
    return {"gc520_default": True, "state": "default-on-with-hantro-fallback",
            "registered_assets": len(registry["assets"]), "hardware_qualified": False}

def wakeword_activation(root, receipt, owner=0):
    """lumenos-wakeword ships installed but OFF: files/modes/models per its receipt, unit gated
    and not enabled, no config/marker, microphone allow gate absent (prepare-wakeword.validate)."""
    spec = importlib.util.spec_from_file_location('wakeword_image_policy', Path(__file__).with_name('prepare-wakeword.py'))
    policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(policy)
    return policy.validate(root, receipt, owner=owner)


def wakeword_files(root, receipt):
    """Inventory records for the wakeword component, after wakeword_activation has bound every
    receipt file to the trusted inventory (exact bytes, sha256, mode; whole app tree). The locked
    onnxruntime wheel has genuinely empty package __init__.py files: only a file whose receipt
    record also says 0 bytes may be empty."""
    return [file_record(root, name, allow_empty=receipt['files'][name].get('bytes') == 0)
            for name in sorted(receipt['files'])]


def control_activation(root,owner=0,policy=None):
    try:path=image_path(root,'usr/share/lumenos/update/platform.json')
    except FileNotFoundError:return {'state':'not-declared'}
    platform=json.loads(path.read_text())
    declared=[api for api in platform.get('ui_api',[]) if type(api) is int and api>=2]
    if not declared:return {'state':'not-declared'}
    if policy is None:
        spec=importlib.util.spec_from_file_location('image_control_policy',Path(__file__).with_name('prepare-control.py'))
        policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)
    result=policy.validate(root,owner=owner)
    # API2: control; API3: face; API4: negotiated pages/rules. Declarations need both components.
    missing=[api for api in declared if api not in result['serves_ui_api']]
    if missing:raise ValueError('image declares UI platform_api %r its control component does not serve'%missing)
    if any(api>=4 for api in declared):
        spec=importlib.util.spec_from_file_location('image_api4_web_policy',Path(__file__).with_name('prepare-web-kiosk.py'))
        web=importlib.util.module_from_spec(spec);spec.loader.exec_module(web)
        try:receipt=json.loads(image_path(root,web.RECEIPT).read_text())
        except (OSError,ValueError)as error:raise ValueError('API4 needs a web component receipt')from error
        web.validate(root,receipt,owner=owner)
        if result.get('face_schemas')!=[1,2]or any(api not in receipt.get('serves_ui_api',[])for api in declared):
            raise ValueError('API4 control/web capabilities differ')
    return result


def indicator_atlas(root, owner=0):
    root = Path(root)
    if not (root / 'usr/local/lib/lumenos-control/native_ownership.py').exists() and not any(
            (root / p).exists() or (root / p).is_symlink() for p in (ATLAS_POLICY.RAW_PATH, ATLAS_POLICY.META_PATH)):
        return {'state': 'not-declared', 'files': []}
    for name in (ATLAS_POLICY.RAW_PATH, ATLAS_POLICY.META_PATH):
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError('missing/linked platform atlas: ' + name)
        limit = ATLAS_POLICY.BYTES if name == ATLAS_POLICY.RAW_PATH else 4096
        if path.stat().st_size > limit:
            raise ValueError('oversized platform atlas: ' + name)
        for parent in (path, *list(path.parents)[:len(Path(name).parts) - 1]):
            info = parent.stat()
            if info.st_uid != owner or stat.S_IMODE(info.st_mode) & 0o022:
                raise ValueError('untrusted platform atlas path: ' + name)
    bad = ATLAS_POLICY.mismatches(lambda name: (root / name).read_bytes())
    if bad:
        raise ValueError('platform atlas differs from committed pin: ' + ', '.join(bad))
    return {'state': 'golden-pinned', **ATLAS_POLICY.expected_pin(),
            'files': [file_record(root, p) for p in (ATLAS_POLICY.RAW_PATH, ATLAS_POLICY.META_PATH)]}


def inspect_root(root, kernel_release, package_manifest, image, dtb, owner=0,
                 ui_component=None, ui_packages=None, mesa_component=None, dim_component=None,
                 mesa_dependencies=None, web_component=None, web_packages=None,
                 gc520_component=None, gc520_dependencies=None, gc520_packages=None,
                 hardware_packages=None, wakeword_component=None, flavor="release", source_commit=None, source_tree_clean=None):
    root = Path(root).resolve(strict=True)
    if flavor not in ("release", "debug"):
        raise ValueError("image flavor must be release or debug")
    if source_commit is not None and (not isinstance(source_commit, str) or re.fullmatch("[0-9a-f]{40}", source_commit) is None):
        raise ValueError("source commit must be 40 lowercase hex")
    if source_tree_clean not in (None, True, False) or (source_commit is None) != (source_tree_clean is None):
        raise ValueError("source commit and tree state are recorded together")
    if flavor == "release" and source_tree_clean is False:
        raise ValueError("release image from a modified checkout")
    if flavor == "release":
        for name in DEBUG_ONLY_FILES:
            if os.path.lexists(root / name):
                raise ValueError(f"debug-only file in release image: {name}")
        for wants in root.glob("etc/systemd/system/*.wants/lumenos-debug-status.*"):
            raise ValueError(f"debug-only unit enabled in release image: {wants.name}")
    control=control_activation(root,owner)
    # Refuse known per-unit data in generic output. Test lexically too: dangling
    # links at these paths are not acceptable substitutes for absent firmware.
    for name in NO_GENERIC_FIRMWARE:
        parent, base = name.rsplit("/", 1)
        try:
            candidate = image_path(root, parent) / base
            if os.path.lexists(candidate):
                raise ValueError(f"per-unit firmware in generic image: {name}")
        except FileNotFoundError:
            pass
    for name in ("etc/lumenos/control.json", "etc/lumenos/control-info.json",
                 "var/lib/lumenos-control-bootstrap", "var/lib/lumenos-control-tls"):
        if os.path.lexists(Path(root) / name):
            raise ValueError(f"per-unit owner identity in generic image: {name}")
    for pattern in ("etc/ssh/ssh_host_*", "etc/NetworkManager/system-connections/*",
                    "var/lib/mirror-firstboot/critical.done", "var/lib/mirror-firstboot/reboot.requested",
                    "etc/lumenos/sensors/enable-*-prototype", "run/lumenos/gc520/session", "var/lib/lumenos-control/*"):
        if list(root.glob(pattern)):
            raise ValueError(f"credentials/provisioned state in generic image: {pattern}")
    for name in RETIRED_FILES:
        if os.path.lexists(Path(root) / name):
            raise ValueError(f"retired component in generic image: {name}")
    for unit in DEFAULT_OFF_UNITS:
        for wants in ("etc/systemd/system/multi-user.target.wants", "etc/systemd/system/default.target.wants",
                      "etc/systemd/system/graphical.target.wants"):
            if os.path.lexists(Path(root) / wants / unit):
                raise ValueError(f"owner-controlled service enabled at boot in generic image: {unit}")
    packages = json.loads(Path(package_manifest).read_text())
    if packages.get("target_architecture") != "arm64" or not packages.get("packages"):
        raise ValueError("missing arm64 installed-package evidence")
    files = [file_record(root, name, elf=True) for name in GPU_FILES + UI_ELF_FILES + MEDIA_ELF_FILES]
    diagnostics = None
    if hardware_packages is not None:
        spec = importlib.util.spec_from_file_location('hardware_acceptance_policy', Path(__file__).with_name('hardware-acceptance-policy.py'))
        policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(policy)
        diagnostics = json.loads(Path(hardware_packages).read_text())
        policy.validate_packages(diagnostics)
        for name in ('lib/firmware/regulatory.db', 'lib/firmware/regulatory.db.p7s'):
            files.append(file_record(root, name))
        for command in policy.COMMANDS:
            candidates = []
            for directory in ('usr/bin', 'usr/sbin', 'bin', 'sbin'):
                try:
                    path = image_path(root, directory + '/' + command)
                    info = path.stat()
                except FileNotFoundError:
                    continue
                if info.st_uid != owner or stat.S_IMODE(info.st_mode) & 0o022 or not stat.S_IMODE(info.st_mode) & 0o111:
                    raise ValueError('unsafe/nonexecutable hardware acceptance tool: ' + command)
                candidates.append(file_record(root, directory + '/' + command, elf=True))
            if not candidates:
                raise ValueError('hardware acceptance tool missing: ' + command)
            if len({item['sha256'] for item in candidates}) != 1:
                raise ValueError('ambiguous hardware acceptance tool: ' + command)
            files.append(candidates[0])
    module_base = f"lib/modules/{kernel_release}/"
    deps = {}
    for line in image_path(root, module_base + "modules.dep").read_text().splitlines():
        name, values = line.split(":", 1)
        deps[name] = values.split()
    visited = set()

    def module(name):
        if name in visited:
            return
        if name not in deps or PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts:
            raise ValueError(f"missing/invalid module dependency: {name}")
        visited.add(name)
        files.append(file_record(root, module_base + name, elf=True))
        for dependency in deps[name]:
            module(dependency)
    for name in AUDIO_MODULES:
        module(name)
    for name in ("etc/asound.conf", "var/lib/alsa/asound.state", "usr/local/sbin/mirror-firstboot"):
        files.append(file_record(root, name))
    files.extend(file_record(root, name) for name in RUNTIME_FILES)
    # Pin fixture bytes to this exact source, not a self-reported root manifest.
    # This checks host-authored corpus custody; decoding/hardware remain untested.
    corpus = "usr/share/lumenos/acceptance/fixtures/"
    expected = Path(__file__).resolve().parents[1] / "rootfs/overlay" / corpus / "manifest.json"
    installed = image_path(root, corpus + "manifest.json")
    if installed.read_bytes() != expected.read_bytes():
        raise ValueError("hardware acceptance fixture manifest differs from source")
    for row in json.loads(expected.read_text())["fixtures"].values():
        record = file_record(root, row["path"].lstrip("/"))
        if record["bytes"] != row["bytes"] or record["sha256"] != row["sha256"]:
            raise ValueError("hardware acceptance fixture bytes differ from pinned source")
    for name in RUNTIME_FILES:
        path = image_path(root, name)
        while True:
            info = path.stat()
            if info.st_uid != owner or stat.S_IMODE(info.st_mode) & 0o022:
                raise ValueError(f"runtime path must be root-owned/non-writable by others: {name}")
            if path == root:
                break
            path = path.parent
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(image_path(root, RUNTIME_FILES[0]).read_text())
    for section, key, value in (("core", "backend", "drm"), ("core", "renderer", "gl"),
                                ("core", "shell", "kiosk"), ("core", "xwayland", "false"),
                                ("output", "name", "LVDS-1"), ("output", "transform", "rotate-90"),
                                ("output", "mode", "current"), ("output", "scale", "1")):
        if config.get(section, key, fallback=None) != value:
            raise ValueError(f"Weston profile mismatch: {section}.{key}")
    dtb = Path(dtb)
    with dtb.open("rb") as stream:
        header = stream.read(8)
    if len(header) != 8 or header[:4] != bytes.fromhex("d00dfeed") or struct.unpack_from(">I", header, 4)[0] != dtb.stat().st_size:
        raise ValueError("DTB header/length mismatch")
    ui = {"state": "not-inspected", "hardware_qualified": False}
    if ui_component is not None:
        # The web UI release (lumenos-ui repo), verified with the same code the
        # on-device updater uses. ui_packages (the legacy Qt runtime receipt) is
        # recorded when given but no longer gates the UI.
        spec = importlib.util.spec_from_file_location("ui_release_policy", Path(__file__).with_name("prepare-ui-release.py"))
        ui_policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui_policy)
        ui = json.loads(Path(ui_component).read_text())
        manifest = ui_policy.validate(root, ui, owner=owner)
        for entry in manifest["files"]:
            files.append(file_record(root, ui["path"] + "/" + entry["path"]))
        files.append(file_record(root, ui["path"] + "/manifest.json"))
        if ui_packages is not None:
            ui["packages"] = json.loads(Path(ui_packages).read_text()).get("packages", [])
    mesa={'state':'not-inspected'}
    if mesa_component is not None:
        mesa=json.loads(Path(mesa_component).read_text())
        lock=json.loads((Path(__file__).resolve().parents[1]/'build/locks/mesa.json').read_text())
        MESA_POLICY.validate_receipt(mesa,lock)
        prefix='opt/lumenos/mesa/26.3.1-nv12-r1/'
        if mesa.get('id')!='mesa-26.3.1-nv12-r1' or mesa.get('archive_sha256')!='71de3e04dac44500128e1d004bad4f394394c05b18548c71cd9fe9ca5d0ae8ee':
            raise ValueError('Mesa image receipt differs from pinned input')
        if mesa.get('prefix')!='/'+prefix.rstrip('/') or not {
                'lib/libEGL_mesa.so.0.0.0','lib/libgbm.so.1.0.0',
                'lib/libgallium-26.3.1.so','lib/gbm/dri_gbm.so'} <= set(mesa.get('files',{})):
            raise ValueError('Mesa receipt lacks the four required DSOs/prefix')
        default=image_path(root,'etc/lumenos/graphics-profile').read_text().strip()
        if default not in ('stock',mesa['id']):
            raise ValueError('graphics default must be stock or the installed Mesa candidate')
        if default!='stock':
            # A candidate default is allowed only with the automatic stock fallback wired in.
            unit=image_path(root,'etc/systemd/system/lumenos-compositor.service').read_text()
            if 'OnFailure=lumenos-graphics-fallback.service' not in unit.splitlines():
                raise ValueError('candidate Mesa default requires the compositor OnFailure stock fallback')
            fallback=image_path(root,'etc/systemd/system/lumenos-graphics-fallback.service').read_text()
            if 'ExecStart=/usr/local/sbin/lumenos-graphics-fallback run' not in fallback.splitlines():
                raise ValueError('graphics fallback unit does not run the fallback')
        if json.loads(image_path(root,prefix+'component.json').read_text())!=mesa:
            raise ValueError('Mesa image and build receipts disagree')
        for name,record in mesa['files'].items():
            if PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts:
                raise ValueError('Mesa receipt path escapes prefix')
            got=file_record(root,prefix+name,elf=name in (
                'lib/libEGL_mesa.so.0.0.0','lib/libgbm.so.1.0.0',
                'lib/libgallium-26.3.1.so','lib/gbm/dri_gbm.so'))
            if got['sha256']!=record['sha256'] or got['bytes']!=record['bytes']:
                raise ValueError('Mesa installed payload mismatch')
            path=image_path(root,prefix+name)
            while True:
                info=path.stat()
                if info.st_uid!=owner or stat.S_IMODE(info.st_mode)&0o022:
                    raise ValueError('Mesa image path must be root-owned/non-writable')
                if path==root:break
                path=path.parent
            files.append(got)
        for name,target in mesa['symlinks'].items():
            link=root/(prefix+name)
            if not link.is_symlink() or os.readlink(link)!=target:
                raise ValueError('Mesa installed symlink differs')
            if not image_path(root,prefix+name).is_relative_to(root/prefix):
                raise ValueError('Mesa symlink escapes prefix')
        files.append(file_record(root,prefix+'component.json'))
    dim={'state':'not-inspected'}
    if dim_component is not None:
        dim=json.loads(Path(dim_component).read_text())
        if dim.get('state')!='installed-prototype-gated' or dim.get('default_activation')!='skipped-unless-prototype-marker':
            raise ValueError('generic dim component must remain prototype gated')
        for name,record in dim['files'].items():
            got=file_record(root,name)
            if got['sha256']!=record['sha256'] or got['bytes']!=record['bytes'] or stat.S_IMODE(image_path(root,name).stat().st_mode)!=record['mode']:
                raise ValueError('dim component differs from source receipt')
        for unit,marker in (('lumenos-dim','enable-dim-prototype'),('lumenos-presence-cam','enable-presence-cam-prototype')):
            text=image_path(root,'etc/systemd/system/'+unit+'.service').read_text()
            if 'ConditionPathExists=/etc/lumenos/sensors/'+marker not in text or 'Restart=no' not in text:
                raise ValueError('dim prototype service gate/restart policy differs')
    dependencies = {'status': 'not-inspected'}
    if mesa_dependencies is not None:
        # Lazy import avoids a cycle: the audit reuses this module's rooted resolver.
        spec = importlib.util.spec_from_file_location('image_dependency_policy', Path(__file__).with_name('audit-mesa-dependencies.py'))
        policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(policy)
        dependencies = json.loads(Path(mesa_dependencies).read_text())
        policy.validate_report(dependencies, mesa)
        for item in dependencies['objects']:
            got = file_record(root, item['path'], elf=True)
            if any(got[k] != item[k] for k in ('bytes', 'sha256')):
                raise ValueError('static dependency report differs from actual image bytes')
    web = {'state': 'not-inspected'}
    web_runtime_packages = {'state': 'not-inspected'}
    if web_component is not None or web_packages is not None:
        if web_component is None or web_packages is None:
            raise ValueError('web component and runtime package receipts required together')
        spec = importlib.util.spec_from_file_location('web_image_policy', Path(__file__).with_name('prepare-web-kiosk.py'))
        policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(policy)
        web = json.loads(Path(web_component).read_text())
        policy.validate(root, web, owner=owner)
        web_runtime_packages = json.loads(Path(web_packages).read_text())
        policy.validate_packages(web_runtime_packages)
        files.extend(file_record(root, name, elf=True) for name in policy.WEB_ELFS)
        # Python GI/typelibs are data checks; do not execute a target interpreter.
        for pattern in ('usr/lib/python3/dist-packages/gi/_gi.cpython-*-aarch64-linux-gnu.so',
                        'usr/lib/aarch64-linux-gnu/girepository-1.0/Gst-1.0.typelib',
                        'usr/lib/aarch64-linux-gnu/girepository-1.0/GstVideo-1.0.typelib'):
            matches = list(root.glob(pattern))
            if len(matches) != 1:
                raise ValueError('missing/ambiguous web native diagnostic dependency: ' + pattern)
            files.append(file_record(root, matches[0].relative_to(root).as_posix(), elf=pattern.endswith('.so')))
        files.extend(file_record(root, name) for name in web['files'])
        files.append(file_record(root, policy.RECEIPT))
    gc520 = {'state': 'not-inspected'}
    gc520_report = {'status': 'not-inspected'}
    gc520_runtime_packages = {'state': 'not-inspected'}
    if any(x is not None for x in (gc520_component, gc520_dependencies, gc520_packages)):
        if any(x is None for x in (gc520_component, gc520_dependencies, gc520_packages)):
            raise ValueError('GC520 component, dependency and package receipts required together')
        spec = importlib.util.spec_from_file_location('root_gc520_audit', Path(__file__).with_name('audit-gc520-dependencies.py'))
        policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(policy)
        gc520 = json.loads(Path(gc520_component).read_text())
        gc520_report = json.loads(Path(gc520_dependencies).read_text())
        policy.P.validate_root(root, gc520, owner=owner)
        policy.validate_report(gc520_report, gc520)
        if policy.audit(root, gc520, owner=owner) != gc520_report:
            raise ValueError('GC520 static report differs from actual staged bytes/graph')
        gc520_runtime_packages = json.loads(Path(gc520_packages).read_text())
        policy.P.validate_packages(gc520_runtime_packages)
        files.extend(file_record(root, policy.P.PREFIX+'/'+n, elf=n in policy.P.ELFS) for n in policy.P.FILES)
    wakeword = {'state': 'not-inspected'}
    if wakeword_component is not None:
        wakeword_receipt = json.loads(Path(wakeword_component).read_text())
        wakeword = wakeword_activation(root, wakeword_receipt, owner)
        files.extend(wakeword_files(root, wakeword_receipt))
    platform_indicator = indicator_atlas(root, owner)
    files.extend(platform_indicator['files'])
    return {"schema_version": 1, "scope": "offline staged files; runtime GPU/audio untested",
            "platform_indicator": platform_indicator,
            "image_flavor": flavor, "source": {"commit": source_commit, "tree_clean": source_tree_clean},
            "kernel_release": kernel_release, "packages": packages["packages"], "files": files, "ui": ui, "mesa":mesa, "dim":dim,
            "mesa_static_dependencies": dependencies,
            "gc520": gc520, "gc520_static_dependencies": gc520_report, "gc520_packages": gc520_runtime_packages,
            "media_activation": media_activation(root, owner),
            "web": web, "web_packages": web_runtime_packages, "control":control, "wakeword": wakeword,
            "hardware_acceptance_packages": diagnostics,
            "boot_components": [{"name": p.name, "bytes": p.stat().st_size, "sha256": digest(p)}
                                for p in (Path(image), dtb)]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    root = modes.add_parser("root")
    for name in ("root", "kernel-release", "packages", "image", "dtb", "manifest"):
        root.add_argument("--" + name, required=True)
    root.add_argument("--ui-component")
    root.add_argument("--ui-packages")
    root.add_argument("--mesa-component")
    root.add_argument("--mesa-dependencies")
    root.add_argument("--gc520-component", required=True)
    root.add_argument("--gc520-dependencies", required=True)
    root.add_argument("--gc520-packages", required=True)
    root.add_argument("--dim-component")
    root.add_argument("--web-component", required=True)
    root.add_argument("--web-packages", required=True)
    root.add_argument("--hardware-packages", required=True)
    root.add_argument("--wakeword-component")
    root.add_argument("--flavor", choices=("release", "debug"), default="release")
    root.add_argument("--source-commit", required=True, help="git rev-parse HEAD the build ran from")
    root.add_argument("--source-tree-clean", choices=("true", "false"), required=True)
    boot = modes.add_parser("boot")
    boot.add_argument("--image", required=True)
    artifacts = modes.add_parser("artifacts")
    artifacts.add_argument("--directory", required=True)
    args = parser.parse_args(argv)
    try:
        if args.mode == "root":
            data = inspect_root(args.root, args.kernel_release, args.packages, args.image, args.dtb,
                                ui_component=args.ui_component, ui_packages=args.ui_packages,
                                mesa_component=args.mesa_component,dim_component=args.dim_component,
                                mesa_dependencies=args.mesa_dependencies,
                                web_component=args.web_component, web_packages=args.web_packages,
                                gc520_component=args.gc520_component, gc520_dependencies=args.gc520_dependencies, gc520_packages=args.gc520_packages,
                                hardware_packages=args.hardware_packages,
                                wakeword_component=args.wakeword_component, flavor=args.flavor,
                                source_commit=args.source_commit, source_tree_clean=args.source_tree_clean == "true")
            Path(args.manifest).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
        elif args.mode == "boot":
            print(json.dumps(check_boot_image(args.image), sort_keys=True))
        else:
            directory = Path(args.directory)
            names = ["mirror-rootfs.img.xz", "mirror-boot.img", "build-components.json", "image-gpu-packages.json",
                     "gc520-component.json", "gc520-static-dependencies.json", "image-gc520-packages.json", "gc520-tests-0.1.0.tar.xz",
                     "mesa-component.json", "mesa-static-dependencies.json", "web-component.json", "image-web-packages.json", "rootfs-layout.json", "image-hardware-acceptance-packages.json"]
            names.extend(n for n in ("userspace-inputs.json", "installed-packages.tsv",
                                      "kernel-build.json", "kernel-checks.json", "ui-component.json",
                                      "image-ui-packages.json", "dim-component.json",
                                      "wakeword-component.json", "image-wakeword-packages.json",
                                      "offline-rootfs-derivation.json") if (directory / n).is_file())
            data = {"schema_version": 1, "scope": "generic input artifacts, not personalized boot or per-unit firmware",
                    "artifacts": [{"name": n, "bytes": (directory / n).stat().st_size,
                                   "sha256": digest(directory / n)} for n in names]}
            (directory / "artifact-manifest.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    except (OSError, ValueError, KeyError, struct.error, configparser.Error) as error:
        print(f"image profile FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
