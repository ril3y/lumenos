#!/usr/bin/env python3
"""Deterministic platform mic strip for native playback. No host install or target execution.

The capsule/arc/stem follow lumenos-ui's 24x24 platform mic icon. The outline means ready;
the filled accent capsule means recording, as in voice-overlay. Native v1 has no app text
or variable wake phrase. Every nontransparent pixel is within the fixed protected band.
"""
import argparse
import hashlib
import json
from pathlib import Path

WIDTH, HEIGHT, PLANES = 1080, 84, 3
BYTES = WIDTH * HEIGHT * 4 * PLANES
SUB = 4


def rounded(x, y, left, top, right, bottom, radius):
    if not left <= x <= right or not top <= y <= bottom:
        return False
    cx = min(max(x, left + radius), right - radius)
    cy = min(max(y, top + radius), bottom - radius)
    return (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2


def pixel(x, y, recording):
    # Fixed opaque plate plus a light outline, not a translucent glyph on arbitrary video.
    if not rounded(x, y, 514, 28, 566, 80, 12):
        return (0, 0, 0, 0)
    if not rounded(x, y, 515.5, 29.5, 564.5, 78.5, 10.5):
        return (220, 220, 220, 255)
    px, py = (x - 540) / 1.4 + 12, (y - 54) / 1.4 + 12
    outer = rounded(px, py, 8.1, 2.1, 15.9, 14.9, 3.9)
    inner = rounded(px, py, 9.9, 3.9, 14.1, 13.1, 2.1)
    body = outer and (recording or not inner)
    radius = ((px - 12) ** 2 + (py - 11) ** 2) ** .5
    arc = py >= 11 and abs(radius - 6.5) <= .9
    caps = any((px - cx) ** 2 + (py - 11) ** 2 <= .9 ** 2 for cx in (5.5, 18.5))
    stem = (px - 12) ** 2 + (py - min(max(py, 17.5), 21)) ** 2 <= .9 ** 2
    if body or arc or caps or stem:
        return (240, 197, 107, 255) if recording else (245, 245, 245, 255)
    return (12, 12, 12, 255)


def atlas():
    raw = bytearray(BYTES)  # plane 0 is entirely transparent
    samples = SUB * SUB
    for plane in (1, 2):
        for y in range(27, 81):
            for x in range(513, 567):
                sums = [0, 0, 0, 0]
                for sy in range(SUB):
                    for sx in range(SUB):
                        r, g, b, a = pixel(x + (sx + .5) / SUB, y + (sy + .5) / SUB, plane == 2)
                        # Premultiplication is exact because subpixels are transparent or opaque.
                        for i, value in enumerate((b, g, r, a)):
                            sums[i] += value
                offset = ((plane * HEIGHT + y) * WIDTH + x) * 4
                raw[offset:offset + 4] = bytes((v + samples // 2) // samples for v in sums)
    return bytes(raw)


def prepare(root):
    root = Path(root)
    if not root.is_dir() or root.is_symlink():
        raise ValueError('atlas root must be a real directory')
    dest = root
    for name in ('usr', 'share', 'lumenos', 'gc520'):
        dest = dest / name
        if dest.is_symlink():
            raise ValueError('atlas directory cannot be a symlink')
        dest.mkdir(mode=0o755, exist_ok=True)
    raw = atlas()
    pin = {'schema': 1, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    for name, data in [('indicator-atlas.argb', raw),
                       ('indicator-atlas.json', (json.dumps(pin, sort_keys=True) + '\n').encode())]:
        path = dest / name
        if path.is_symlink():
            raise ValueError('atlas file cannot be a symlink')
        path.write_bytes(data)
        path.chmod(0o644)
    return pin


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.root), sort_keys=True))
