#!/usr/bin/env bash
# Write the owner site's web icon files into ../../server/site from icon.svg (the source):
#   icon.svg      the favicon, copied unchanged
#   icon-32.png   served as /favicon.ico for browsers that ask for it anyway
#   icon-180.png  apple-touch-icon (home-screen icon): full-bleed square, no transparency
# Needs rsvg-convert (librsvg) and magick (ImageMagick 7). Run it after changing icon.svg and
# commit the result; tests/test_owner_site_build.py checks the copy and the pixel sizes.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SITE="${1:-$HERE/../../server/site}"
cp "$HERE/icon.svg" "$SITE/icon.svg"
for size in 32 180; do
    rsvg-convert -w "$size" -h "$size" "$HERE/icon.svg" |
        magick png:- -background '#0f3b36' -alpha remove -alpha off -strip \
            -define png:exclude-chunks=date,time "$SITE/icon-$size.png"
done
