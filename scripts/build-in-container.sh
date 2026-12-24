#!/usr/bin/env bash
# Run only after selecting a trusted checkout; image builds need chroot mounts.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
MODE=${1:-image}
shift || true
case "$MODE" in image|kernel|slot|reproducibility|checks) ;; *) echo "unknown mode: $MODE" >&2; exit 2 ;; esac
if [[ "$MODE" == image || "$MODE" == slot || "$MODE" == reproducibility ]]; then
    # Builds record the exact source commit and copy the overlay from git blobs, inside a
    # container that mounts only this checkout. Refuse now (before docker build) if the
    # git directory lives outside it, e.g. a `git worktree`: use a full clone.
    python3 -I "$REPO/scripts/source-identity.py" --repo "$REPO" --bind-mount >/dev/null
fi
GC520_SDK=${LUMENOS_GC520_SDK:-}
CONTROL_DIST=${LUMENOS_CONTROL_DIST:-}
BUILD_ARGS=()
while (( $# )); do
    case "$1" in
        --control-dist) CONTROL_DIST=${2:?missing control helper dist}; shift 2 ;;
        --gc520-sdk) GC520_SDK=${2:?missing GC520 SDK}; shift 2 ;;
        *) BUILD_ARGS+=("$1"); shift ;;
    esac
done
if [[ "$MODE" == image || "$MODE" == reproducibility ]]; then
    [[ -n "$GC520_SDK" ]] || { echo 'prepared --gc520-sdk PATH required before starting container build' >&2; exit 2; }
fi
if [[ -n "$GC520_SDK" ]]; then
    GC520_SDK="$(realpath -e "$GC520_SDK")"
    [[ -d "$GC520_SDK" ]] || { echo 'GC520 SDK must be a prepared directory' >&2; exit 2; }
fi
if [[ "$MODE" == image || "$MODE" == reproducibility ]]; then
    [[ -n "$CONTROL_DIST" ]] || { echo 'reviewed --control-dist PATH required before container build' >&2; exit 2; }
fi
if [[ -n "$CONTROL_DIST" ]]; then
    CONTROL_DIST="$(realpath -e "$CONTROL_DIST")"
    python3 "$REPO/scripts/build-control-helper.py" --verify-dist "$CONTROL_DIST" >/dev/null
fi
BASE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["builder_base"])' "$REPO/build/locks/userspace.json")"
TAG=lumenos-build:locked
docker build --build-arg "BUILDER_BASE=$BASE" -f "$REPO/build/containers/system.Containerfile" -t "$TAG" "$REPO"
DOCKER_FLAGS=(--rm --mount "type=bind,src=$REPO,dst=/workspace" --workdir /workspace)
# The checkout is owned by the host user, the build runs as root: let git read it.
DOCKER_FLAGS+=(--env GIT_CONFIG_COUNT=1 --env GIT_CONFIG_KEY_0=safe.directory --env GIT_CONFIG_VALUE_0=/workspace)
DOCKER_FLAGS+=(--env "LUMENOS_IMAGE_FLAVOR=${LUMENOS_IMAGE_FLAVOR:-release}")
if [[ -n ${LUMENOS_MESA_ARCHIVE:-} ]]; then
    MESA_INPUT="$(realpath -e "$LUMENOS_MESA_ARCHIVE")"
    DOCKER_FLAGS+=(--mount "type=bind,src=$MESA_INPUT,dst=/inputs/mesa-candidate.tar.xz,readonly" \
        --env LUMENOS_MESA_ARCHIVE=/inputs/mesa-candidate.tar.xz)
fi
if [[ -n "$GC520_SDK" ]]; then
    DOCKER_FLAGS+=(--mount "type=bind,src=$GC520_SDK,dst=/inputs/gc520-sdk,readonly" \
        --env LUMENOS_GC520_SDK=/inputs/gc520-sdk)
fi
if [[ -n "$CONTROL_DIST" ]]; then
    DOCKER_FLAGS+=(--mount "type=bind,src=$CONTROL_DIST,dst=/inputs/control-helper,readonly" --env LUMENOS_CONTROL_DIST=/inputs/control-helper)
fi
if [[ "$MODE" == image || "$MODE" == reproducibility ]]; then DOCKER_FLAGS+=(--privileged); fi
docker run "${DOCKER_FLAGS[@]}" "$TAG" bash scripts/build-system.sh --mode "$MODE" "${BUILD_ARGS[@]}"
