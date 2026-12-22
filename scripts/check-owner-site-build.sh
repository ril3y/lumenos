#!/usr/bin/env bash
# Rebuild the owner site (services/lumenos-control/site-src) into a temporary folder and fail if
# the committed build output in services/lumenos-control/server/site differs. The image build host
# needs no Node because that output is committed; this check keeps it honest.
#
#   scripts/check-owner-site-build.sh          # check (installs deps from the lockfile if needed)
#   scripts/check-owner-site-build.sh --update # rebuild in place instead (same as npm run build)
#
# Without node/npm it prints SKIP and exits 0, unless LUMENOS_REQUIRE_OWNER_BUILD=1 (build-system.sh
# --mode checks and CI set it), which makes a missing toolchain a failure.
# LUMENOS_OWNER_SITE_DIR overrides the compared folder (tests only).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$REPO/services/lumenos-control/site-src"
SITE="${LUMENOS_OWNER_SITE_DIR:-$REPO/services/lumenos-control/server/site}"
OUTPUTS=(index.html app.js app.css owner.css)

if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
    if [[ "${LUMENOS_REQUIRE_OWNER_BUILD:-0}" == 1 ]]; then
        echo "owner site build check needs node/npm (pinned in site-src/package.json engines)" >&2; exit 1
    fi
    echo "SKIP owner site build check: node/npm not installed"
    exit 0
fi

cd "$SRC"
# The build is only byte-reproducible with the pinned Node/npm (package.json engines). Refuse others.
want_node=$(node -p "require('./package.json').engines.node"); want_npm=$(node -p "require('./package.json').engines.npm")
have_node=$(node --version); have_node=${have_node#v}; have_npm=$(npm --version)
if [[ "$have_node" != "$want_node" || "$have_npm" != "$want_npm" ]]; then
    echo "WRONG TOOLCHAIN: need node $want_node / npm $want_npm, have node $have_node / npm $have_npm" >&2; exit 1
fi
# Build with exactly the pinned toolchain: (re)install from package-lock.json when node_modules is
# missing or was installed from a different lockfile (the stamp records the lockfile it came from).
STAMP=node_modules/.lumenos-package-lock.sha256
want="$(sha256sum package-lock.json | cut -d' ' -f1)"
if [[ ! -d node_modules || "$(cat "$STAMP" 2>/dev/null || true)" != "$want" ]]; then
    npm ci --ignore-scripts --no-audit --no-fund >&2
    echo "$want" >"$STAMP"
fi

if [[ "${1:-}" == "--update" ]]; then
    npx --no-install vite build --logLevel warn
    exit 0
fi

# Source gates: strict typecheck, lint (react-hooks compiler rules), formatting.
npm run --silent typecheck >&2
npm run --silent lint >&2
npm run --silent format:check >/dev/null

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
npx --no-install vite build --logLevel error --outDir "$TMP/site" >/dev/null

status=0
for name in "${OUTPUTS[@]}"; do
    if ! cmp -s "$TMP/site/$name" "$SITE/$name"; then
        echo "STALE: services/lumenos-control/server/site/$name differs from a fresh build" >&2
        status=1
    fi
done
# Only the fixed outputs may be emitted: no hashed chunks or stray assets.
extra="$(cd "$TMP/site" && ls -A | grep -vxF "${OUTPUTS[@]/#/-e}" || true)"
if [[ -n "$extra" ]]; then
    echo "UNEXPECTED build outputs: $extra" >&2
    status=1
fi
# The CSP allows no inline script or style.
if grep -Eiq '<style|<script(>| [^>]*>[^<])| style=' "$SITE/index.html" ||
    grep -Eio '<script[^>]*>' "$SITE/index.html" | grep -vq 'src="/app.js"'; then
    echo "INLINE script/style found in services/lumenos-control/server/site/index.html" >&2
    status=1
fi
if (( status )); then
    echo "Run: (cd services/lumenos-control/site-src && npm run build) and commit the result." >&2
    exit 1
fi
echo "Owner site build output is up to date (${OUTPUTS[*]})"
