#!/usr/bin/env bash
# Public source -> kernel -> generic rootfs -> install resource bundle entrypoint.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
MODE=image
WORK="$REPO/build/out/system"
PROFILE=mirror-cma256
# The A/B slot kernel (kernel/config/profiles.json): the initramfs needs loop, overlay,
# squashfs and erofs built in, so the slot never uses the flash image's kernel.
AB_PROFILE=mirror-cma256-ab1
INSTALLER_FORMAT=1
RELEASE_REPOSITORY=ril3y/lumenos
TAG=${LUMENOS_RELEASE_TAG:-}
# OS release version recorded in slot.json (the factory slot's downgrade-guard identity and the only
# version an OS channel for this slot may name); default 0.0.0-dev.<commit12>.
OS_VERSION=${LUMENOS_OS_VERSION:-}
GC520_SDK=${LUMENOS_GC520_SDK:-}
CONTROL_DIST=${LUMENOS_CONTROL_DIST:-}
WAKEWORD_MODELS=${LUMENOS_WAKEWORD_MODELS:-}
while (( $# )); do
    case "$1" in
        --mode) MODE=${2:?}; shift 2 ;;
        --work) WORK="$(realpath -m "${2:?}")"; shift 2 ;;
        --control-dist) CONTROL_DIST="$(realpath -e "${2:?}")"; shift 2 ;;
        --gc520-sdk) GC520_SDK="$(realpath -e "${2:?}")"; shift 2 ;;
        --wakeword-models) WAKEWORD_MODELS="$(realpath -e "${2:?}")"; shift 2 ;;
        --profile) PROFILE=${2:?}; shift 2 ;;
        --ab-profile) AB_PROFILE=${2:?}; shift 2 ;;
        --tag) TAG=${2:?}; shift 2 ;;
        --version) OS_VERSION=${2:?}; shift 2 ;;
        --installer-format) INSTALLER_FORMAT=${2:?}; shift 2 ;;
        --repository) RELEASE_REPOSITORY=${2:?}; shift 2 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done
case "$MODE" in image|kernel|slot|reproducibility|checks) ;; *) echo "unknown mode" >&2; exit 2 ;; esac
[[ "$INSTALLER_FORMAT" == 1 || "$INSTALLER_FORMAT" == 2 ]] || { echo "unsupported installer format" >&2; exit 2; }
cd "$REPO"
[[ "$WORK" != / && "$WORK" != "$REPO" && "$REPO" != "$WORK"/* ]] || { echo "unsafe build work directory" >&2; exit 2; }
if [[ "$MODE" == checks ]]; then
    mkdir -p "$REPO/build/out/test-tmp"
    export TMPDIR="$REPO/build/out/test-tmp"
    # Declared check dependencies (CI installs them; see .github/workflows/checks.yml):
    # python3-aiohttp for the HTTP/Unix transport tests, cc + libpam0g-dev for the PAM helper
    # gate, openssl, and Node >= 18 for the owner face-model tests. A missing one fails here
    # instead of turning into a silent skip.
    export LUMENOS_REQUIRE_TRANSPORT=1
    python3 -I -c 'import aiohttp' || { echo "checks need python3-aiohttp" >&2; exit 1; }
    command -v ssh-keygen >/dev/null || { echo "checks need openssh-client" >&2; exit 1; }
    command -v openssl >/dev/null || { echo "checks need openssl" >&2; exit 1; }
    node -e 'process.exit(Number(process.versions.node.split(".")[0])>=18?0:1)' \
        || { echo "checks need Node >= 18 for node --test" >&2; exit 1; }
    for suite in test_overlay_copy.py test_source_identity.py test_stage_apt_trust.py test_release_slot.py test_make_candidate.py test_candidate_format2.py test_release_statement.py test_boot_slot.py test_image_packages.py test_image_profile.py test_compositor_gate.py test_amp_installer.py test_kernel_build.py test_system_build.py test_camera_sensors.py test_camera_broker.py test_camera_broker_process.py test_camera_private_persistence.py test_ab_persistence.py test_ab_prepare_userdata.py test_presence_diagnostic.py test_ui_image.py test_ui_state.py test_mesa_image.py test_mesa_dependencies.py test_dim_image.py test_lumenos_update.py test_lumenos_os_update.py test_os_channel.py test_os_delta_runtime.py test_os_delta_update.py test_os_delta_transport.py test_os_delta_tooling.py test_os_release.py test_update_unit_contract.py test_update_dispatch.py test_update_policy.py test_managed_media.py test_lumenos_media.py test_lumenos_media_stage.py test_prepare_button.py test_apps_tooling.py test_web_kiosk.py test_gc520_image.py test_cog_native_ack.py; do
        python3 -I -m unittest discover -s tests -p "$suite"
    done
    # Paired face-power/voice consent and hostile feed reads, including the dim application seam.
    for suite in test_dim_face_sleep.py test_face_sleep_consent.py test_indicator_atlas.py; do
        python3 -I -m unittest discover -s tests -p "$suite"
    done
    # Owner site: pinned toolchain, typecheck/lint/format, committed output == fresh build. Required here.
    export LUMENOS_REQUIRE_OWNER_BUILD=1
    bash scripts/check-owner-site-build.sh
    python3 -I -m unittest discover -s tests -p test_owner_site_build.py
    # Every control suite, including the face, owner-site, runtime and transport tests.
    for suite in tests/test_control_*.py; do
        python3 -I -m unittest discover -s tests -p "${suite#tests/}"
    done
    # Wake-word client: lease races, packaging, image wiring (models/runtime tests skip without them).
    for suite in tests/test_wakeword_*.py; do
        python3 -I -m unittest discover -s tests -p "${suite#tests/}"
    done
    # Face fixtures are the cross-repo contract: edits must regenerate MANIFEST.sha256 (the UI
    # repo keeps a byte-identical copy and checks the same manifest).
    (cd tests/fixtures/face && sha256sum --strict --quiet -c MANIFEST.sha256)
    python3 -I - <<'PY'
from pathlib import Path
root = Path('tests/fixtures/face')
listed = sorted(line.split('  ', 1)[1] for line in (root / 'MANIFEST.sha256').read_text().splitlines())
present = sorted(str(p.relative_to(root)) for p in root.rglob('*') if p.is_file() and p.name != 'MANIFEST.sha256')
if listed != present:
    raise SystemExit('face fixtures differ from MANIFEST.sha256: %r' % sorted(set(listed) ^ set(present)))
PY
    node --test tests/face-model.test.mjs
    bash -n image/build-image.sh scripts/build-kernel.sh scripts/build-system.sh scripts/build-in-container.sh image/publish-candidate.sh
    exit
fi
IMAGE_FLAVOR=${LUMENOS_IMAGE_FLAVOR:-release}
[[ "$IMAGE_FLAVOR" == release || "$IMAGE_FLAVOR" == debug ]] || { echo "LUMENOS_IMAGE_FLAVOR must be release or debug" >&2; exit 2; }
if [[ "$MODE" != kernel ]]; then
    # Before any kernel build or deletion: readable git metadata (no fallback), and a
    # clean checkout for a release. build-image.sh records the commit in its receipt.
    SOURCE_ARGS=(--repo "$REPO")
    if [[ "$IMAGE_FLAVOR" == release ]]; then SOURCE_ARGS+=(--require-clean); fi
    SOURCE_COMMIT="$(python3 -I scripts/source-identity.py "${SOURCE_ARGS[@]}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["commit"])')"
    # Slot identity (slot.json tag, OS channel tag): explicit --tag, else the commit.
    TAG=${TAG:-lumenos-${SOURCE_COMMIT:0:12}}
    [[ "$TAG" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$ && "${TAG,,}" != latest ]] || { echo "invalid --tag: $TAG" >&2; exit 2; }
fi
# A/B slot from the release root image just built: ab1 kernel, build-slot, receipt.
# It is built BEFORE the bundle, which carries it under image/ (image/ab-slot/,
# image/ab-slot-build.json) so release-manifest.json and the archive pin it.
build_slot() {
    [[ ! -e "$WORK/ab-kernel" && ! -e "$WORK/ab-slot" && ! -e "$WORK/ab-slot-build.json" ]] \
        || { echo "slot outputs already exist under $WORK" >&2; exit 2; }
    python3 -I scripts/build-kernel.py --work "$WORK/ab-kernel" --profile "$AB_PROFILE"
    python3 -I image/ab/build-release-slot.py --image-dist "$WORK/image/dist" \
        --kernel-dist "$WORK/ab-kernel/dist" --tag "$TAG" --expect-commit "$SOURCE_COMMIT" \
        ${OS_VERSION:+--version "$OS_VERSION"} \
        --out "$WORK/ab-slot" --receipt "$WORK/ab-slot-build.json"
}
package_bundle() {
    python3 -I scripts/package-system.py --kernel "$WORK/kernel/dist" --image "$WORK/image/dist" \
        --ab-slot "$WORK/ab-slot" --ab-slot-receipt "$WORK/ab-slot-build.json" --output "$WORK/dist" \
        --installer-format "$INSTALLER_FORMAT" --repository "$RELEASE_REPOSITORY" --tag "$TAG"
}
if [[ "$MODE" == slot ]]; then
    [[ -f "$WORK/image/dist/build-components.json" ]] || { echo "slot mode needs a finished image build in $WORK" >&2; exit 2; }
    # The bundle is made from kernel/dist, image/dist and the slot; an older one lacks the slot.
    [[ ! -e "$WORK/dist" ]] || { echo "$WORK/dist exists without the A/B slot; remove it (slot mode re-makes it from kernel/dist and image/dist)" >&2; exit 2; }
    build_slot
    package_bundle
    exit
fi
if [[ "$MODE" != kernel ]]; then
    [[ -n "$GC520_SDK" ]] || { echo "--gc520-sdk PATH required" >&2; exit 2; }
    python3 -I gc520-runtime/build.py --sdk "$GC520_SDK" --verify-sdk
    [[ -n "$CONTROL_DIST" ]] || { echo "--control-dist PATH required" >&2; exit 2; }
    python3 scripts/build-control-helper.py --verify-dist "$CONTROL_DIST" >/dev/null
    # Missing immutable Mesa input must fail before spending a kernel build.
    python3 -I image/prepare-mesa.py --verify-only
    # Wakeword models are not in git (services/lumenos-wakeword/README.md "Models in the image").
    [[ -n "$WAKEWORD_MODELS" ]] || { echo "--wakeword-models PATH (or LUMENOS_WAKEWORD_MODELS) required" >&2; exit 2; }
    WAKEWORD_MODELS="$(realpath -e "$WAKEWORD_MODELS")"
    python3 -I image/prepare-wakeword.py --verify-models --models-source "$WAKEWORD_MODELS" --runtime onnx
fi
if [[ "$MODE" == reproducibility ]]; then
    # Never turn a build or file-list match into a bit-reproducibility claim.
    bash "$0" --mode image --work "$WORK/first" --profile "$PROFILE" --tag "$TAG" --gc520-sdk "$GC520_SDK" --control-dist "$CONTROL_DIST" --wakeword-models "$WAKEWORD_MODELS"
    # Final dist is self-contained; keep no first-pass build tree during pass2.
    rm -rf "$WORK/first/kernel" "$WORK/first/image"
    bash "$0" --mode image --work "$WORK/second" --profile "$PROFILE" --tag "$TAG" --gc520-sdk "$GC520_SDK" --control-dist "$CONTROL_DIST" --wakeword-models "$WAKEWORD_MODELS"
    python3 -I "$REPO/scripts/compare-builds.py" "$WORK/first/dist" "$WORK/second/dist" \
        --report "$WORK/reproducibility.json"
    exit
fi
[[ ! -e "$WORK" ]] || { echo "work directory must be fresh: $WORK" >&2; exit 2; }
mkdir -p "$WORK"
python3 -I scripts/build-kernel.py --work "$WORK/kernel" --profile "$PROFILE"
if [[ "$MODE" == kernel ]]; then exit; fi
bash image/build-image.sh "$WORK/image" --kernel-dist "$WORK/kernel/dist" --gc520-sdk "$GC520_SDK" --control-dist "$CONTROL_DIST" --wakeword-models "$WAKEWORD_MODELS"
build_slot
package_bundle
echo "candidate inputs ready: python3 -I image/make-candidate.py --build $WORK --out OUT --source-commit $SOURCE_COMMIT"
