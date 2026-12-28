#!/usr/bin/env bash
# mirror-screenshot.sh — save a screenshot of what a LumenOS Mirror is showing right now.
#
#   scripts/debug/mirror-screenshot.sh [OUT.png]
#
# Reads the frame the display controller is scanning out (DRM/KMS "kmsgrab" in ffmpeg),
# so it captures exactly what is on the glass: the face, cards, toasts, the compositor.
# Nothing on the Mirror is changed. It needs no debug build and no compositor restart.
# Root is needed on the Mirror only to read the scanout buffer.
#
# The panel is landscape (1920x1080) and the compositor rotates it to portrait
# (weston.ini transform=rotate-90). The script turns the capture upright (1080x1920).
#
# Environment: MIRROR=user@host (default mirror@192.168.1.196)
#              SUDO="sudo -n" (default; use "sudo" with an interactive terminal to be asked)
#              SSH_OPTS="..." extra ssh/scp options (key, known_hosts), split on spaces
#
# Screenshots can show private things (location, calendar, messages, camera preview).
# Check every image before you share it or commit it.
set -euo pipefail

MIRROR="${MIRROR:-mirror@192.168.1.196}"
SUDO="${SUDO:-sudo -n}"
OUT="${1:-mirror-$(date +%Y%m%d-%H%M%S).png}"
REMOTE="/tmp/lumenos-screenshot-$$.png"
read -r -a OPTS <<<"${SSH_OPTS:-}"

# Run on the Mirror: find the LVDS display's DRM card (no fixed card number),
# grab one frame, rotate it upright, and make it readable for the copy back.
read -r -d '' REMOTE_SCRIPT <<EOF || true
set -eu
card=""
for status in /sys/class/drm/card*-LVDS-1/status; do
  [ "\$(cat "\$status")" = connected ] || continue
  card="\$(basename "\$(dirname "\$status")")"; card="\${card%%-*}"
done
[ -n "\$card" ] || { echo "no connected LVDS display found" >&2; exit 1; }
transform="\$(sed -n 's/^transform=//p' /etc/xdg/weston/weston.ini 2>/dev/null | head -n1)"
case "\$transform" in
  rotate-90)  rotate="transpose=1" ;;
  rotate-270) rotate="transpose=2" ;;
  rotate-180) rotate="hflip,vflip" ;;
  *)          rotate="null" ;;
esac
# One root step (sudo may not cache credentials without a terminal): capture, then hand the
# file to the SSH user so it can be copied and removed without root.
owner="\$(id -u):\$(id -g)"
$SUDO sh -c "timeout 20 ffmpeg -nostdin -hide_banner -loglevel error -y -device /dev/dri/\$card \
  -f kmsgrab -i - -frames:v 1 -vf hwdownload,format=bgr0,\$rotate $REMOTE && chown \$owner $REMOTE"
EOF

ssh "${OPTS[@]}" -o BatchMode=yes -o ConnectTimeout=6 "$MIRROR" "$REMOTE_SCRIPT"
trap 'ssh "${OPTS[@]}" -o BatchMode=yes -o ConnectTimeout=6 "$MIRROR" "rm -f $REMOTE" </dev/null >/dev/null 2>&1 || true' EXIT
scp -q "${OPTS[@]}" -o BatchMode=yes "$MIRROR:$REMOTE" "$OUT"
echo "$OUT"
