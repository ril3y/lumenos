#!/usr/bin/env python3
"""Deterministic platform mic strip for native playback. No host install or target execution.

The capsule/arc/stem follow lumenos-ui's 24x24 platform mic icon. The outline means ready;
the filled accent capsule means recording, as in voice-overlay. Native v1 has no app text
or variable wake phrase. Every nontransparent pixel is within the fixed protected band.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile

WIDTH, HEIGHT, PLANES = 1080, 84, 3
BYTES = WIDTH * HEIGHT * 4 * PLANES
SUB = 4
LOCK = Path(__file__).resolve().parents[1] / 'build/locks/indicator-atlas.json'
RAW_PATH = 'usr/share/lumenos/gc520/indicator-atlas.argb'
META_PATH = 'usr/share/lumenos/gc520/indicator-atlas.json'


def expected_pin():
    pin = json.loads(LOCK.read_bytes())
    if (type(pin) is not dict or set(pin) != {'schema', 'bytes', 'sha256'}
            or type(pin['schema']) is not int or pin['schema'] != 1
            or type(pin['bytes']) is not int or pin['bytes'] != BYTES
            or type(pin['sha256']) is not str or len(pin['sha256']) != 64
            or any(c not in '0123456789abcdef' for c in pin['sha256'])):
        raise ValueError('invalid committed indicator atlas pin')
    return pin


def mismatches(read):
    pin = expected_pin()
    raw, metadata = read(RAW_PATH), read(META_PATH)
    bad = []
    if raw is None or len(raw) != pin['bytes'] or hashlib.sha256(raw).hexdigest() != pin['sha256']:
        bad.append(RAW_PATH)
    try:
        value = json.loads(metadata) if metadata is not None else None
        if (type(value) is not dict or set(value) != set(pin)
                or type(value['schema']) is not int or type(value['bytes']) is not int
                or type(value['sha256']) is not str or value != pin):
            bad.append(META_PATH)
    except (ValueError, UnicodeError):
        bad.append(META_PATH)
    return bad


def rounded(x, y, left, top, right, bottom, radius):
    if not left <= x <= right or not top <= y <= bottom:
        return False
    cx = min(max(x, left + radius), right - radius)
    cy = min(max(y, top + radius), bottom - radius)
    return (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2


def pixel(x, y, recording):
    # Fixed opaque plate plus a light outline, not a translucent glyph on arbitrary video.
    # All coordinates are fixed-point integers. x/y have denominator 8; glyph
    # coordinates below have denominator 280 (scale 7/5, stroke width 9/5).
    if not rounded(x, y, 4112, 224, 4528, 640, 96):
        return (0, 0, 0, 0)
    if not rounded(x, y, 4124, 236, 4516, 628, 84):
        return (220, 220, 220, 255)
    px, py = 25 * (x - 4320) + 3360, 25 * (y - 432) + 3360
    outer = rounded(px, py, 2268, 588, 4452, 4172, 1092)
    inner = rounded(px, py, 2772, 1092, 3948, 3668, 588)
    body = outer and (recording or not inner)
    radius2 = (px - 3360) ** 2 + (py - 3080) ** 2
    arc = py >= 3080 and 1568 ** 2 <= radius2 <= 2072 ** 2
    caps = any((px - cx) ** 2 + (py - 3080) ** 2 <= 252 ** 2 for cx in (1540, 5180))
    stem = (px - 3360) ** 2 + (py - min(max(py, 4900), 5880)) ** 2 <= 252 ** 2
    if body or arc or caps or stem:
        return (193, 243, 226, 255) if recording else (245, 245, 245, 255)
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
                        r, g, b, a = pixel(8 * x + 2 * sx + 1, 8 * y + 2 * sy + 1, plane == 2)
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
        if not dest.exists():
            dest.mkdir(mode=0o755)
            dest.chmod(0o755)  # Image permissions must not inherit the builder's restrictive umask.
    raw = atlas()
    pin = {'schema': 1, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    expected = expected_pin()
    if pin != expected:
        raise ValueError('generated indicator atlas differs from the committed golden pin')
    outputs = [('indicator-atlas.argb', raw),
               ('indicator-atlas.json', (json.dumps(pin, sort_keys=True) + '\n').encode())]
    if any((dest / name).is_symlink() for name, _ in outputs):
        raise ValueError('atlas file cannot be a symlink')
    with tempfile.TemporaryDirectory(prefix='.indicator-atlas-', dir=dest) as name:
        temp = Path(name)
        for filename, data in outputs:
            path = temp / filename
            with path.open('xb') as stream:
                stream.write(data)
                stream.flush()
                os.fchmod(stream.fileno(), 0o644)
                os.fsync(stream.fileno())
            os.replace(path, dest / filename)
        fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return pin


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.root), sort_keys=True))
