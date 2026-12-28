#!/usr/bin/env bash
# mirror-screenshot.sh — save a screenshot of what a LumenOS Mirror's display shows.
#
#   MIRROR=<ssh target> scripts/debug/mirror-screenshot.sh OUT.png
#
# An administrator diagnostic, not an app or agent capability. It reads the frame the display
# controller is scanning out (ffmpeg "kmsgrab", root on the Mirror) and streams one PNG back over
# SSH. No file is written on the Mirror and no display, compositor or configuration setting changes.
# kmsgrab captures one scanout plane (the compositor's output on LumenOS), not a composition of
# every hardware plane or cursor.
#
# Required:    MIRROR   an SSH target: user@host or a Host alias from your SSH config.
# Optional:    MIRROR_SSH_CONFIG  an SSH config file to use (ssh -F), e.g. for a key or known_hosts.
#              MIRROR_SUDO        how to get root on the Mirror:
#                                 noninteractive (default) sudo -n, needs passwordless sudo
#                                 stdin    sudo -S, reads the password from this script's stdin
#                                 root     the SSH target is already root
#
# The panel is landscape (1920x1080); LumenOS rotates it to portrait in weston.ini. The script
# reads that transform and saves the picture upright. An unknown transform is an error, not a guess.
#
# Screenshots can show private things (location, calendar, agent messages, camera preview).
# Check every image before you share or commit it.
set -euo pipefail

out="${1:?usage: MIRROR=<ssh target> $0 OUT.png}"
target="${MIRROR:?set MIRROR to the SSH target of the Mirror (user@host or an SSH config alias)}"
case "${MIRROR_SUDO:-noninteractive}" in
  noninteractive) sudo_cmd="sudo -n" ;;
  stdin)          sudo_cmd="sudo -S -p ''" ;;
  root)           sudo_cmd="" ;;
  *) echo "MIRROR_SUDO must be noninteractive, stdin or root" >&2; exit 2 ;;
esac
[ ! -e "$out" ] && [ ! -L "$out" ] || { echo "refusing to overwrite existing $out" >&2; exit 2; }

ssh_cmd=(ssh -o BatchMode=yes -o ConnectTimeout=8)
[ -z "${MIRROR_SSH_CONFIG:-}" ] || ssh_cmd+=(-F "$MIRROR_SSH_CONFIG")

max_bytes=$((32 * 1024 * 1024))

# Runs on the Mirror. Writes only the PNG to stdout; diagnostics go to stderr.
IFS= read -r -d '' remote_script <<EOF || true
set -eu
cards=""
for status in /sys/class/drm/card*-LVDS-1/status; do
  [ -r "\$status" ] || continue
  [ "\$(cat "\$status")" = connected ] || continue
  name=\$(basename "\$(dirname "\$status")"); cards="\$cards \${name%%-*}"
done
set -- \$cards
[ "\$#" -eq 1 ] || { echo "expected exactly one connected LVDS display, found \$#" >&2; exit 3; }
card=\$1
transform=\$(sed -n 's/^transform=//p' /etc/xdg/weston/weston.ini 2>/dev/null | head -n 1)
case "\$transform" in
  rotate-90)  rotate=transpose=1 ;;
  rotate-270) rotate=transpose=2 ;;
  rotate-180) rotate=hflip,vflip ;;
  normal|"")  rotate=null ;;
  *) echo "unsupported weston transform: \$transform" >&2; exit 3 ;;
esac
exec $sudo_cmd timeout 20 ffmpeg -nostdin -hide_banner -loglevel error -device "/dev/dri/\$card" \
  -f kmsgrab -i - -frames:v 1 -vf "hwdownload,format=bgr0,\$rotate" -f image2pipe -c:v png -
EOF

dir=$(dirname -- "$out")
tmp=$(mktemp "$dir/.mirror-screenshot.XXXXXX")
trap 'rm -f -- "$tmp"' EXIT
set +e
if [ "${MIRROR_SUDO:-}" = stdin ]; then
  "${ssh_cmd[@]}" "$target" "$remote_script" | head -c $((max_bytes + 1)) > "$tmp"
  status=("${PIPESTATUS[@]}")
else
  "${ssh_cmd[@]}" "$target" "$remote_script" < /dev/null | head -c $((max_bytes + 1)) > "$tmp"
  status=("${PIPESTATUS[@]}")
fi
set -e
# Checked first: when the cap stops reading, ssh ends with SIGPIPE.
size=$(stat -c %s -- "$tmp")
[ "$size" -le "$max_bytes" ] || { echo "capture larger than $max_bytes bytes; discarded" >&2; exit 1; }
[ "${status[0]}" -eq 0 ] || { echo "capture failed on the Mirror (exit ${status[0]})" >&2; exit 1; }
[ "${status[1]}" -eq 0 ] || { echo "could not save the capture locally (exit ${status[1]})" >&2; exit 1; }
# Sanity check, not full validation: a PNG starts with its signature and ends with the IEND chunk.
if [ "$(head -c 8 -- "$tmp" | od -An -tx1 | tr -d ' \n')" != 89504e470d0a1a0a ] ||
   [ "$(tail -c 8 -- "$tmp" | od -An -tx1 | tr -d ' \n')" != 49454e44ae426082 ]; then
  echo "the Mirror did not return a complete PNG; discarded" >&2; exit 1
fi
# Private until you have checked it: screenshots can show personal information.
chmod 0600 -- "$tmp"
# A hard link publishes atomically and fails if anything (a file, directory or symlink) now has the name.
ln -T -- "$tmp" "$out" 2>/dev/null || { echo "refusing to overwrite $out (created meanwhile)" >&2; exit 2; }
rm -f -- "$tmp"
trap - EXIT
echo "$out"
