#!/usr/bin/env python3
"""Generate LumenOS's own demo media (CC0, no third-party bytes).

demo-video.h264  Annex-B H.264 High 4.2, 1080x1920, 60 fps, 12 s (GC520 player input)
demo-video.mp4   the same stream in MP4 (Hantro/GStreamer fallback input)
chime.wav        48 kHz S16LE stereo two-note chime, 1.6 s (pure Python, deterministic)

The GC520 player only takes 60/1 fps with explicit BT.601 limited-range colorimetry.
GStreamer's h264parse sets the range only when primaries, transfer AND matrix are all in
the SPS, and ffmpeg's -color_* options do not reach libx264, so the four fields go through
-x264-params (docs/lumenos-gc520-bringup-log.md, "VPU-decoded import r2").
Video needs ffmpeg with libx264 and drawtext. Run:
  python3 scripts/media/make-demo-assets.py services/lumenos-media/assets
The output directory gets a manifest.json with sizes and SHA-256 of every file.
"""
import hashlib
import json
import math
import struct
import subprocess
import sys
import wave
from pathlib import Path

RATE = 48000


def chime(path):
    notes = ((0.0, 880.0), (0.28, 1318.5))      # A5 then E6
    length = int(RATE * 1.6)
    frames = bytearray()
    for i in range(length):
        t = i / RATE
        value = 0.0
        for start, freq in notes:
            if t >= start:
                age = t - start
                envelope = min(1.0, age / 0.005) * math.exp(-age * 3.2)
                value += envelope * (math.sin(2 * math.pi * freq * age) + 0.25 * math.sin(4 * math.pi * freq * age))
        sample = int(max(-1.0, min(1.0, value * 0.32)) * 32767)
        frames += struct.pack('<hh', sample, sample)
    with wave.open(str(path), 'wb') as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(bytes(frames))


def video(h264, mp4):
    # A slow hue sweep with a clock-like counter: easy to judge smoothness by eye.
    source = ("color=c=black:s=1080x1920:r=60:d=12,format=yuv420p,"
              "geq=lum='16+40*(1+sin(2*PI*(Y/1920+T/6)))':"
              "cb='128+60*sin(2*PI*(X/1080+T/4))':cr='128+60*cos(2*PI*(Y/1920-T/5))',"
              "drawbox=x='540+380*sin(2*PI*t/4)-60':y='960+700*sin(2*PI*t/6)-60':w=120:h=120:color=white@0.9:t=fill,"
              "drawtext=text='LumenOS':fontsize=120:fontcolor=white:x=(w-tw)/2:y=300,"
              "drawtext=text='video test %{eif\\:n\\:d\\:4}':fontsize=64:fontcolor=white:x=(w-tw)/2:y=1560")
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', source,
                    '-c:v', 'libx264', '-preset', 'slow', '-crf', '30', '-profile:v', 'high', '-level:v', '4.2',
                    '-pix_fmt', 'yuv420p', '-g', '60', '-keyint_min', '60', '-sc_threshold', '0',
                    '-x264-params', 'colorprim=smpte170m:transfer=smpte170m:colormatrix=smpte170m:range=tv',
                    '-flags', '+bitexact', '-fflags', '+bitexact', '-threads', '1',
                    '-bsf:v', 'h264_mp4toannexb', '-f', 'h264', str(h264)], check=True)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-r', '60', '-i', str(h264), '-c', 'copy',
                    '-flags', '+bitexact', '-fflags', '+bitexact', '-movflags', '+faststart',
                    str(mp4)], check=True)


def main(argv):
    if len(argv) != 2:
        sys.exit('usage: make-demo-assets.py OUTPUT_DIR')
    out = Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    video(out / 'demo-video.h264', out / 'demo-video.mp4')
    chime(out / 'chime.wav')
    files = {}
    for name in ('demo-video.h264', 'demo-video.mp4', 'chime.wav'):
        data = (out / name).read_bytes()
        files[name] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    (out / 'manifest.json').write_text(json.dumps(
        {'schema': 1, 'license': 'CC0-1.0', 'generator': 'scripts/media/make-demo-assets.py',
         'files': files}, indent=1, sort_keys=True) + '\n')
    print(json.dumps(files, indent=1))


if __name__ == '__main__':
    main(sys.argv)
