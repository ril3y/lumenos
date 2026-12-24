#!/usr/bin/env bash
# Public source -> kernel -> generic rootfs -> install resource bundle entrypoint.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
MODE=image
WORK="$REPO/build/out/system"
PROFILE=mirror-cma256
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
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done
case "$MODE" in image|kernel|reproducibility|checks) ;; *) echo "unknown mode" >&2; exit 2 ;; esac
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
    for suite in test_overlay_copy.py test_image_packages.py test_image_profile.py test_compositor_gate.py test_amp_installer.py test_kernel_build.py test_system_build.py test_camera_sensors.py test_presence_diagnostic.py test_ui_image.py test_ui_state.py test_mesa_image.py test_mesa_dependencies.py test_dim_image.py test_lumenos_update.py test_lumenos_os_update.py test_os_channel.py test_managed_media.py test_web_kiosk.py test_gc520_image.py; do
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
    bash -n image/build-image.sh scripts/build-kernel.sh scripts/build-system.sh scripts/build-in-container.sh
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
    bash "$0" --mode image --work "$WORK/first" --profile "$PROFILE" --gc520-sdk "$GC520_SDK" --control-dist "$CONTROL_DIST" --wakeword-models "$WAKEWORD_MODELS"
    # Final dist is self-contained; keep no first-pass build tree during pass2.
    rm -rf "$WORK/first/kernel" "$WORK/first/image"
    bash "$0" --mode image --work "$WORK/second" --profile "$PROFILE" --gc520-sdk "$GC520_SDK" --control-dist "$CONTROL_DIST" --wakeword-models "$WAKEWORD_MODELS"
    python3 -I "$REPO/scripts/compare-builds.py" "$WORK/first/dist" "$WORK/second/dist" \
        --report "$WORK/reproducibility.json"
    exit
fi
[[ ! -e "$WORK" ]] || { echo "work directory must be fresh: $WORK" >&2; exit 2; }
mkdir -p "$WORK"
python3 -I scripts/build-kernel.py --work "$WORK/kernel" --profile "$PROFILE"
if [[ "$MODE" == kernel ]]; then exit; fi
bash image/build-image.sh "$WORK/image" --kernel-dist "$WORK/kernel/dist" --gc520-sdk "$GC520_SDK" --control-dist "$CONTROL_DIST" --wakeword-models "$WAKEWORD_MODELS"
python3 -I scripts/package-system.py --kernel "$WORK/kernel/dist" --image "$WORK/image/dist" \
    --output "$WORK/dist"
