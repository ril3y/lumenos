#!/usr/bin/env bash
# Publish a candidate (derived or fresh, with its A/B slot set if any) as a GitHub pre-release, then prove the published
# asset is byte-identical to the descriptor. Outward-facing: run only with the
# owner's approval. Usage: image/publish-candidate.sh WORK_DIR NOTES_FILE
# With LUMENOS_OS_CHANNEL_DIR=OUT (image/prepare-os-release.py's signed output for this WORK) the
# channel is attached too; image-stable.json makes a normal, latest release (what Mirrors poll at
# releases/latest/download/image-stable.json), image-beta.json keeps it a pre-release.
set -euo pipefail
WORK=$1; NOTES=$2
DESC="$WORK/candidate-descriptor.json"
# Producer-only format 2: no reviewed installer bridge/tool table ships yet.
# No environment flag, metadata claim or valid signature can bypass this gate.
python3 -I - "$DESC" <<'PYFORMAT'
import json,sys
schema=json.load(open(sys.argv[1])).get('schema')
if type(schema) is not int or schema != 1:
    sys.exit('format 2 publication unavailable: reviewed installer bridge/tool policy is not shipped')
PYFORMAT
read -r REPO TAG ASSET SHA BYTES COMMIT < <(python3 -I -c '
import json,sys; d=json.load(open(sys.argv[1]))
print(d["github"]["repository"], d["github"]["tag"], d["github"]["asset"], d["archive"]["sha256"], d["archive"]["bytes"], d["source_commit"])' "$DESC")
ARCHIVE="$WORK/$ASSET"; RELJSON="$WORK/${ASSET%.tar}.release.json"
[[ "$(sha256sum < "$ARCHIVE" | cut -d' ' -f1)" == "$SHA" && "$(stat -c %s "$ARCHIVE")" == "$BYTES" ]]
# The source commit must be fetchable from the release repository.
gh api "repos/$REPO/commits/$COMMIT" --jq .sha | grep -qx "$COMMIT"
# The A/B slot set lives inside the archive (image/ab-slot/, image/ab-slot-build.json, pinned by
# its release-manifest.json). Its five slot files are also published flat, so an OS channel made
# by make-os-channel.py --candidate can use this release's download URL as --base-url; each flat
# copy must be the archived member byte for byte.
SLOT_ASSETS=()
if [[ -f "$WORK/ab-slot-descriptor.json" ]]; then
    python3 -I - "$WORK" "$ARCHIVE" <<'PY'
import hashlib,json,sys,tarfile
from pathlib import Path
w=Path(sys.argv[1])
with tarfile.open(sys.argv[2],'r:') as tar:
    files=json.loads(tar.extractfile('release-manifest.json').read())['files']
for name in ('slot.json','Image','imx8mm-mirror.dtb','initrd','root.img'):
    want=files.get('image/ab-slot/'+name)
    if want is None or hashlib.sha256((w/'ab-slot'/name).read_bytes()).hexdigest()!=want:
        sys.exit('flat slot asset is not the archived member: '+name)
PY
    SLOT_ASSETS=("$WORK/ab-slot-descriptor.json" \
        "$WORK/ab-slot/slot.json" "$WORK/ab-slot/Image" "$WORK/ab-slot/imx8mm-mirror.dtb" \
        "$WORK/ab-slot/initrd" "$WORK/ab-slot/root.img")
fi
RELEASE_FLAGS=(--prerelease); TITLE="LumenOS Mirror candidate ${TAG#lumenos-candidate-}"
CHANNEL_ASSETS=(); CHANNEL_FILE=
if [[ -n "${LUMENOS_OS_CHANNEL_DIR:-}" ]]; then
    (( ${#SLOT_ASSETS[@]} )) || { echo "an OS channel needs a candidate with its A/B slot set" >&2; exit 2; }
    # Exactly one signed channel for THIS candidate's tag and slot, verified as the device would.
    CHANNEL_FILE=$(python3 -I "$(dirname "$0")/prepare-os-release.py" --check-dir "$LUMENOS_OS_CHANNEL_DIR" "$WORK")
    # check-dir admitted this exact directory inventory, including signed delta refs.
    for channel_asset in "$LUMENOS_OS_CHANNEL_DIR"/*; do
        [[ "${channel_asset##*/}" == slot.json ]] || CHANNEL_ASSETS+=("$channel_asset")
    done
    if [[ "$CHANNEL_FILE" == image-stable.json ]]; then
        RELEASE_FLAGS=(--latest); TITLE="LumenOS Mirror OS ${TAG#lumenos-}"
    fi
fi
gh release create "$TAG" -R "$REPO" "${RELEASE_FLAGS[@]}" --target "$COMMIT" \
    --title "$TITLE" --notes-file "$NOTES" \
    "$ARCHIVE" "$RELJSON" "$DESC" "${SLOT_ASSETS[@]}" "${CHANNEL_ASSETS[@]}"
# Read back what GitHub serves.
CHECK=$(mktemp -d)
gh release download "$TAG" -R "$REPO" -p "$ASSET" -D "$CHECK"
[[ "$(sha256sum < "$CHECK/$ASSET" | cut -d' ' -f1)" == "$SHA" ]]
for channel_asset in "${CHANNEL_ASSETS[@]}"; do
    channel_name=${channel_asset##*/}
    gh release download "$TAG" -R "$REPO" -p "$channel_name" -D "$CHECK"
    cmp "$CHECK/$channel_name" "$channel_asset"
done
if [[ "$CHANNEL_FILE" == image-stable.json ]]; then
    # What a Mirror fetches: releases/latest must now serve exactly this signed channel.
    for f in "$CHANNEL_FILE" "$CHANNEL_FILE.sig"; do
        curl -fsSL "https://github.com/$REPO/releases/latest/download/$f" -o "$CHECK/$f"
        cmp "$CHECK/$f" "$LUMENOS_OS_CHANNEL_DIR/$f"
    done
fi
rm -rf "$CHECK"
python3 -I - "$DESC" <<'PY'
import json,sys
p=sys.argv[1]; d=json.load(open(p)); d['github']['published']=True
open(p,'w').write(json.dumps(d,indent=2,sort_keys=True)+'\n')
PY
gh release upload "$TAG" -R "$REPO" --clobber "$DESC"
echo "published $REPO $TAG; asset read back sha256 $SHA"
