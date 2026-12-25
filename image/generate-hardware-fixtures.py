#!/usr/bin/env python3
"""Author CC0 synthetic color rectangles; encode host-only, never open devices.

No downloaded footage, camera frames, audio, account data or proprietary blobs.
Exact generated bitstreams are committed/pinned; regeneration requires review if
the installed encoder differs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

SPECS = {'h264': ('vpu-g1-8.h264', 'libx264', 'h264', 128, 96),
         'hevc': ('vpu-g2-8.hevc', 'libx265', 'hevc', 128, 96),
         'gc520': ('gc520-portrait-8.h264', 'libx264', 'h264', 1080, 1920)}


def yuv(width, height):
    # 8 authored limited-range BT601 frames. A moving bright rectangle on grey
    # gives distinct frames without any third-party image or text source.
    out = bytearray()
    for index in range(8):
        plane = bytearray([32 + index * 4]) * (width * height)
        left, top = (index * 12) % (width // 2), (index * 8) % (height // 2)
        for row in range(top, top + height // 4):
            start = row * width + left
            plane[start:start + width // 4] = bytes([192]) * (width // 4)
        out.extend(plane)
        out.extend(bytes([112 + index]) * (width * height // 4))
        out.extend(bytes([144 - index]) * (width * height // 4))
    return out


def generate(destination):
    destination.mkdir(parents=True, exist_ok=False)
    rows = {}
    version = subprocess.check_output(['ffmpeg', '-version'], text=True).splitlines()[0]
    for key, (name, encoder, codec, width, height) in SPECS.items():
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'synthetic.yuv'
            data = yuv(width, height); raw.write_bytes(data)
            args = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-n',
                    '-f', 'rawvideo', '-pixel_format', 'yuv420p', '-video_size', f'{width}x{height}',
                    '-framerate', '60', '-i', str(raw), '-an', '-frames:v', '8',
                    '-map_metadata', '-1', '-vf', 'setsar=1', '-r', '60', '-fps_mode', 'cfr',
                    '-c:v', encoder, '-threads', '1', '-preset', 'veryfast',
                    '-color_range', 'tv', '-colorspace', 'smpte170m', '-color_primaries', 'smpte170m',
                    '-color_trc', 'smpte170m', '-g', '8', '-bf', '0', '-qp', '28']
            if codec == 'h264':
                args += ['-profile:v', 'high', '-level:v', '4.2' if key == 'gc520' else '3.1',
                         '-x264-params', 'threads=1:lookahead_threads=1:scenecut=0:force-cfr=1:'
                         # ffmpeg's -color_* do not reach libx264; GStreamer sets the range only
                         # when primaries, transfer and matrix are all signalled (GC520 needs it).
                         'colorprim=smpte170m:transfer=smpte170m:colormatrix=smpte170m:range=tv']
            else:
                args += ['-profile:v', 'main', '-x265-params',
                         'pools=none:frame-threads=1:wpp=0:log-level=error:scenecut=0']
            args += ['-f', codec, str(destination / name)]
            subprocess.run(args, check=True, timeout=120)
            encoded = (destination / name).read_bytes()
            rows[key] = {'path': '/usr/share/lumenos/acceptance/fixtures/' + name,
                         'bytes': len(encoded), 'sha256': hashlib.sha256(encoded).hexdigest(),
                         'codec': codec, 'width': width, 'height': height, 'frames': 8,
                         'fps': [60, 1], 'raw_yuv420_sha256': hashlib.sha256(data).hexdigest()}
    manifest = {'schema': 1, 'license': 'CC0-1.0', 'scope': 'authored synthetic host-encoded fixtures; hardware unqualified',
                'generator': 'image/generate-hardware-fixtures.py', 'encoder': version, 'fixtures': rows}
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('new_destination', type=Path)
    generate(parser.parse_args().new_destination)
