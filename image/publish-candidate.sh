#!/usr/bin/env bash
# Publish a derived candidate as a GitHub pre-release, then prove the published
# asset is byte-identical to the descriptor. Outward-facing: run only with the
# owner's approval. Usage: image/publish-candidate.sh WORK_DIR NOTES_FILE
set -euo pipefail
WORK=$1; NOTES=$2
DESC="$WORK/candidate-descriptor.json"
read -r REPO TAG ASSET SHA BYTES COMMIT < <(python3 -I -c '
import json,sys; d=json.load(open(sys.argv[1]))
print(d["github"]["repository"], d["github"]["tag"], d["github"]["asset"], d["archive"]["sha256"], d["archive"]["bytes"], d["source_commit"])' "$DESC")
ARCHIVE="$WORK/$ASSET"; RELJSON="$WORK/${ASSET%.tar}.release.json"
[[ "$(sha256sum < "$ARCHIVE" | cut -d' ' -f1)" == "$SHA" && "$(stat -c %s "$ARCHIVE")" == "$BYTES" ]]
# The source commit must be fetchable from the release repository.
gh api "repos/$REPO/commits/$COMMIT" --jq .sha | grep -qx "$COMMIT"
gh release create "$TAG" -R "$REPO" --prerelease --target "$COMMIT" \
    --title "LumenOS Mirror candidate ${TAG#lumenos-candidate-}" --notes-file "$NOTES" \
    "$ARCHIVE" "$RELJSON" "$DESC"
# Read back what GitHub serves.
CHECK=$(mktemp -d)
gh release download "$TAG" -R "$REPO" -p "$ASSET" -D "$CHECK"
[[ "$(sha256sum < "$CHECK/$ASSET" | cut -d' ' -f1)" == "$SHA" ]]
rm -rf "$CHECK"
python3 -I - "$DESC" <<'PY'
import json,sys
p=sys.argv[1]; d=json.load(open(p)); d['github']['published']=True
open(p,'w').write(json.dumps(d,indent=2,sort_keys=True)+'\n')
PY
gh release upload "$TAG" -R "$REPO" --clobber "$DESC"
echo "published $REPO $TAG; asset read back sha256 $SHA"
