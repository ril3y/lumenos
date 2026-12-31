#!/usr/bin/env python3
"""Generate Boo's bundled media. Everything is synthesized here: no recordings, no downloads.

media/creak.wav    a door creak: a stick-slip pulse train through wooden resonances (3 s)
media/whisper.wav  whisper-like texture: noise shaped by moving vowel formants (4 s)
media/thunder.wav  a crack and a long rumble: filtered brown noise (5 s)
media/sting.wav    the sound of "Face in the glass": a low uneasy drone that builds, then a
                   sharp hit as the face rushes at the glass (5.9 s)
media/face.mp4     "Face in the glass": a pale face fades in from the fog, its eyes glow,
                   then it rushes at the glass and fades away (6 s, 360 frames, no audio)
media/face.webp    poster for the owner page, a frame from the rush (540x960)

Sounds are WAV PCM s16le, 48 kHz mono, written by pure Python (stdlib only).
The video needs numpy and ffmpeg with libx264 and libwebp. It is encoded with the
qualified media-v1 recipe copied from scripts/media/make-demo-assets.py (X264 below is that
script's list, unchanged): High@4.2, 1080x1920, yuv420p, 60/1 fps CFR, BT.601 limited-range
VUI through -x264-params, SAR 1:1, MP4 encoded straight from the source (not a remux).

Run from anywhere:
  python3 -I apps/boo/make-media.py [--out apps/boo/media] [--only audio|video]
The script checks every output with ffprobe and exits non-zero if anything is off profile.
"""
import argparse
import array
import hashlib
import json
import math
import random
import shutil
import subprocess
import sys
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
RATE = 48000
FRAMES, FPS = 360, 60
WIDTH, HEIGHT = 1080, 1920
# Rendered at half size, scaled up by ffmpeg (bicubic): the picture is soft fog and glow anyway.
RW, RH = WIDTH // 2, HEIGHT // 2
# Copied verbatim from scripts/media/make-demo-assets.py. Do not edit here alone.
X264 = ['-c:v', 'libx264', '-preset', 'slow', '-crf', '30', '-profile:v', 'high', '-level:v', '4.2',
        '-pix_fmt', 'yuv420p', '-g', '60', '-keyint_min', '60', '-sc_threshold', '0',
        '-x264-params', 'colorprim=smpte170m:transfer=smpte170m:colormatrix=smpte170m:range=tv',
        '-flags', '+bitexact', '-fflags', '+bitexact', '-threads', '1']


# ---------------------------------------------------------------- audio (pure Python)

class Bandpass:
    """RBJ biquad band-pass, constant 0 dB peak gain."""

    def __init__(self, freq, q):
        self.set(freq, q)
        self.x1 = self.x2 = self.y1 = self.y2 = 0.0

    def set(self, freq, q):
        w = 2 * math.pi * freq / RATE
        alpha = math.sin(w) / (2 * q)
        a0 = 1 + alpha
        self.b0, self.b2 = alpha / a0, -alpha / a0
        self.a1, self.a2 = -2 * math.cos(w) / a0, (1 - alpha) / a0

    def __call__(self, x):
        y = self.b0 * x + self.b2 * self.x2 - self.a1 * self.y1 - self.a2 * self.y2
        self.x2, self.x1, self.y2, self.y1 = self.x1, x, self.y1, y
        return y


def smooth(a, b, x):
    t = min(1.0, max(0.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def creak(rng, seconds=3.0):
    n = int(RATE * seconds)
    bands = [Bandpass(520, 9), Bandpass(1150, 12), Bandpass(2350, 7), Bandpass(3900, 5)]
    gains = [1.0, 0.8, 0.5, 0.25]
    out, phase = [], 0.0
    for i in range(n):
        t = i / RATE
        # The door opens in two pushes; the slip rate rises and wobbles as it goes.
        push = smooth(0.05, 0.35, t) * (1 - smooth(1.25, 1.45, t)) + \
            smooth(1.6, 1.85, t) * (1 - smooth(2.7, 2.95, t))
        rate = 28 + 55 * smooth(0.0, 2.9, t) + 9 * math.sin(2 * math.pi * 1.7 * t) + rng.uniform(-6, 6)
        phase += rate / RATE
        x = 0.0
        if phase >= 1.0:
            phase -= 1.0
            x = push * rng.uniform(0.6, 1.0)
        x += push * rng.uniform(-0.02, 0.02)
        out.append(sum(g * b(x) for g, b in zip(gains, bands)))
    return out


def whisper(rng, seconds=4.0):
    n = int(RATE * seconds)
    vowels = [(700, 1220, 2600), (400, 2000, 2700), (320, 900, 2400), (550, 1700, 2500)]
    formants = [Bandpass(f, 6) for f in vowels[0]]
    hiss = Bandpass(5200, 1.6)
    # Syllables: (start, length, vowel, hiss amount). "hhh-sss" breaths, never words.
    syll, t = [], 0.25
    while t < seconds - 0.6:
        length = rng.uniform(0.22, 0.5)
        syll.append((t, length, rng.randrange(len(vowels)), rng.choice((0.3, 0.6, 1.2))))
        t += length + rng.uniform(0.05, 0.25)
    out, current = [], -1
    for i in range(n):
        t = i / RATE
        env, sib = 0.0, 0.0
        for k, (s, length, v, h) in enumerate(syll):
            if s <= t < s + length:
                x = (t - s) / length
                env = math.sin(math.pi * x) ** 1.5
                sib = h * (1 - x) ** 2
                if k != current:
                    current = k
                    for band, f in zip(formants, vowels[v]):
                        band.set(f * rng.uniform(0.93, 1.07), 6)
                break
        noise = rng.uniform(-1, 1)
        voice = formants[0](noise) + 0.7 * formants[1](noise) + 0.35 * formants[2](noise)
        tail = smooth(0.0, 0.2, t) * (1 - smooth(seconds - 0.3, seconds, t))
        out.append(tail * (env * voice + sib * hiss(noise) + 0.015 * noise))
    return out


def thunder(rng, seconds=5.0):
    n = int(RATE * seconds)
    crack = Bandpass(1800, 0.8)
    swells = [(rng.uniform(0.4, 3.5), rng.uniform(0.25, 0.7), rng.uniform(0.4, 1.0)) for _ in range(6)]
    brown, low1, low2, out = 0.0, 0.0, 0.0, []
    k = 1 - math.exp(-2 * math.pi * 160 / RATE)
    for i in range(n):
        t = i / RATE
        white = rng.uniform(-1, 1)
        brown = 0.997 * brown + 0.05 * white
        low1 += k * (brown - low1)
        low2 += k * (low1 - low2)
        rumble_env = smooth(0.05, 0.4, t) * math.exp(-t / 1.7)
        rumble_env *= 0.55 + sum(a * math.exp(-((t - c) / w) ** 2) for c, w, a in swells)
        crack_env = math.exp(-t / 0.06) * (t < 0.4)
        tail = 1 - smooth(seconds - 0.5, seconds, t)
        out.append(tail * (rumble_env * 6.0 * low2 + crack_env * 0.6 * crack(white)))
    return out


# When the face rushes in face.mp4, measured on the committed clip: the mean brightness of
# the picture (ffmpeg signalstats YAVG) climbs from 4.0 s, changes most between two frames at
# 4.25 s and peaks at 4.30 s. The hit starts on the frame of the biggest change.
RUSH = 4.25


def sting(rng, seconds=5.9, hit=RUSH):
    """The companion sound of the face video. It is a little shorter than the 6 s picture,
    because a video's sound may never outlast it."""
    n = int(RATE * seconds)
    # The drone: two low notes a tritone apart, each doubled a few cents off so it beats, with
    # enough harmonics to be heard on a small speaker. It never settles.
    voices = [(55.0, 1.0), (55.6, 0.8), (77.8, 0.7), (78.5, 0.55), (110.9, 0.35)]
    harmonics = [(1, 1.0), (2, 0.55), (3, 0.4), (4, 0.22), (6, 0.12)]
    air = Bandpass(420, 2.5)                       # breathy noise that swells with the drone
    shriek = [Bandpass(1380, 14), Bandpass(1955, 14), Bandpass(2770, 12), Bandpass(3920, 9)]
    crack = Bandpass(2400, 0.7)
    out = []
    for i in range(n):
        t = i / RATE
        noise = rng.uniform(-1, 1)
        # Builds slowly, faster in the last second, and holds its breath just before the hit.
        build = 0.2 * smooth(0.0, 0.6, t) + 0.5 * smooth(0.4, hit - 0.1, t) ** 2 + \
            0.38 * smooth(hit - 1.1, hit - 0.08, t)
        build *= 1 - 0.85 * smooth(hit - 0.07, hit - 0.01, t)
        wobble = 1 + 0.25 * math.sin(2 * math.pi * (0.7 + 0.5 * t) * t)
        drone = sum(g * h * math.sin(2 * math.pi * f * k * t) for f, g in voices for k, h in harmonics)
        x = build * (0.26 * drone * wobble + 2.0 * air(noise) * smooth(1.0, hit, t))
        after = t - hit
        if after >= 0:
            # The hit: a noise crack, a thump that drops from 150 to 45 Hz, and a cluster of
            # ringing high notes that do not agree with each other. Then a low tail.
            thump = math.sin(2 * math.pi * (45 * after + 105 * 0.09 * (1 - math.exp(-after / 0.09))))
            ring = sum(b(noise) for b in shriek)
            x *= math.exp(-after / 0.9)
            x += 1.6 * math.exp(-after / 0.035) * crack(noise) + 1.3 * math.exp(-after / 0.22) * thump + \
                2.2 * math.exp(-after / 0.45) * ring * smooth(0.0, 0.004, after)
        else:
            for b in shriek:
                b(noise)
            crack(noise)
        out.append(x * (1 - smooth(seconds - 0.5, seconds, t)))
    return out


def write_wav(path, samples, peak=0.7):
    top = max(abs(s) for s in samples) or 1.0
    pcm = array.array('h', (int(round(s / top * peak * 32767)) for s in samples))
    if sys.byteorder != 'little':
        pcm.byteswap()
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


# ---------------------------------------------------------------- video (numpy + ffmpeg)

def render_frames(np):
    """Yield yuv420p frames (bytes) at RW x RH. Pure function of the frame index."""
    ys, xs = np.mgrid[0:RH, 0:RW].astype(np.float32)
    # y in [-1, 1] down the frame, x in the same units (narrower range).
    X = (xs - RW / 2) / (RH / 2)
    Y = (ys - RH / 2) / (RH / 2)

    def sstep(a, b, v):
        t = np.clip((v - a) / (b - a), 0, 1)
        return t * t * (3 - 2 * t)

    def ellipse(u, v, cx, cy, a, b, soft):
        d = np.sqrt(((u - cx) / a) ** 2 + ((v - cy) / b) ** 2)
        return 1 - sstep(1 - soft, 1 + soft, d)

    def ease(a, b, t):
        return float(smooth(a, b, t))

    for f in range(FRAMES):
        t = f / FPS
        fog = 0.5 + 0.25 * np.sin(X * 5.0 + t * 0.6) * np.sin(Y * 3.1 - t * 0.45) + \
            0.25 * np.sin(X * 9.0 - Y * 4.0 + t * 0.9)
        background = 0.03 + 0.07 * fog

        # Timeline: fade in 0.8-3.6 s, eyes flare at 3.7 s, rush 4.0-4.3 s, hold, fade out 5.1-6 s.
        alpha = 0.85 * ease(0.8, 3.6, t) + 0.15 * ease(3.9, 4.05, t)
        alpha *= 1 - ease(5.1, 5.9, t)
        scale = 0.55 + 1.05 * ease(4.0, 4.3, t)
        sway = 0.03 * math.sin(2 * math.pi * t / 2.7) * (1 - ease(4.0, 4.3, t))
        cy = -0.05 + 0.02 * math.sin(2 * math.pi * t / 3.3)
        u = (X - sway) / scale
        v = (Y - cy) / scale

        head = ellipse(u, v, 0, 0, 0.32, 0.42, 0.08)
        shade = 0.62 + 0.18 * (1 - np.clip(np.sqrt(u * u + (v + 0.12) ** 2) / 0.45, 0, 1))
        sockets = ellipse(u, v, -0.12, -0.06, 0.075, 0.095, 0.35) + ellipse(u, v, 0.12, -0.06, 0.075, 0.095, 0.35)
        mouth = ellipse(u, v, 0, 0.2, 0.055, 0.085, 0.35)
        blink = 1 - 0.9 * math.exp(-((t - 2.8) / 0.05) ** 2)
        flare = 0.6 + 0.4 * ease(3.6, 3.8, t)
        r_pupil = 0.022 * (1 + 0.6 * ease(3.6, 3.8, t))
        pupils = (np.exp(-((u + 0.12) ** 2 + ((v + 0.06) / blink) ** 2) / (2 * r_pupil ** 2)) +
                  np.exp(-((u - 0.12) ** 2 + ((v + 0.06) / blink) ** 2) / (2 * r_pupil ** 2)))
        face = head * shade * (1 - 0.85 * np.clip(sockets + mouth, 0, 1)) + flare * pupils
        flash = 0.25 * math.exp(-((t - 4.3) / 0.08) ** 2)

        luma = background * (1 - alpha * head) + alpha * face + flash
        Yp = (16 + 219 * np.clip(luma, 0, 1)).astype(np.uint8)

        # Chroma at quarter area: a faint teal tint, colder on the face.
        h2 = head[::2, ::2] * alpha
        Cb = (130 + 3 * h2).astype(np.uint8)
        Cr = (125 - 6 * h2).astype(np.uint8)
        yield Yp.tobytes() + Cb.tobytes() + Cr.tobytes()


def video(mp4):
    import numpy as np
    cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-y',
           '-f', 'rawvideo', '-pix_fmt', 'yuv420p', '-s', '%dx%d' % (RW, RH), '-r', str(FPS), '-i', '-',
           '-vf', 'scale=%d:%d:flags=bicubic,setsar=1' % (WIDTH, HEIGHT), *X264,
           '-an', '-map_metadata', '-1', '-movflags', '+faststart', '-f', 'mp4', str(mp4)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for frame in render_frames(np):
        proc.stdin.write(frame)
    proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit('ffmpeg failed encoding %s' % mp4)


def poster(mp4, webp, at=4.45):
    subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-y', '-ss', '%.3f' % at, '-i', str(mp4),
                    '-frames:v', '1', '-vf', 'scale=540:960:flags=bicubic', '-map_metadata', '-1',
                    '-c:v', 'libwebp', '-quality', '80', '-flags', '+bitexact', '-f', 'webp', str(webp)],
                   check=True)


# ---------------------------------------------------------------- checks

QUALIFIED = {'codec_name': 'h264', 'profile': 'High', 'level': '42', 'width': '1080', 'height': '1920',
             'pix_fmt': 'yuv420p', 'sample_aspect_ratio': '1:1', 'r_frame_rate': '60/1',
             'avg_frame_rate': '60/1', 'field_order': 'progressive', 'color_range': 'tv',
             'color_space': 'smpte170m', 'color_primaries': 'smpte170m', 'color_transfer': 'smpte170m'}


def probe_video(mp4):
    out = subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-show_entries',
                          'stream=index,codec_type,codec_name,profile,level,width,height,pix_fmt,'
                          'sample_aspect_ratio,r_frame_rate,avg_frame_rate,field_order,color_range,'
                          'color_space,color_primaries,color_transfer,nb_frames,nb_read_frames,duration',
                          '-of', 'json', str(mp4)], check=True, capture_output=True, text=True).stdout
    streams = json.loads(out)['streams']
    if len(streams) != 1 or streams[0]['codec_type'] != 'video':
        raise SystemExit('%s: expected exactly one video track, got %r' % (mp4, streams))
    s = {k: str(v) for k, v in streams[0].items()}
    bad = {k: (s.get(k), want) for k, want in QUALIFIED.items() if s.get(k) != want}
    if bad or s.get('nb_read_frames') != str(FRAMES) or s.get('nb_frames') != str(FRAMES):
        raise SystemExit('%s is off profile: %r frames=%s/%s' % (mp4, bad, s.get('nb_frames'), s.get('nb_read_frames')))
    return s


def check_wav(path, max_seconds=6.0):
    with wave.open(str(path), 'rb') as w:
        info = {'channels': w.getnchannels(), 'sample_width': w.getsampwidth(),
                'rate': w.getframerate(), 'frames': w.getnframes()}
    info['seconds'] = round(info['frames'] / info['rate'], 3)
    if info['sample_width'] != 2 or info['rate'] != RATE or info['seconds'] > max_seconds:
        raise SystemExit('%s: unexpected WAV %r' % (path, info))
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=HERE / 'media')
    parser.add_argument('--only', choices=('audio', 'video'))
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    report = {}
    if args.only in (None, 'audio'):
        for name, make, seed in (('creak.wav', creak, 1), ('whisper.wav', whisper, 2), ('thunder.wav', thunder, 3),
                                 ('sting.wav', sting, 4)):
            write_wav(out / name, make(random.Random(seed)))
            report[name] = check_wav(out / name)
    if args.only in (None, 'video'):
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            raise SystemExit('ffmpeg and ffprobe are needed for the video')
        encoders = subprocess.run(['ffmpeg', '-hide_banner', '-encoders'], capture_output=True, text=True).stdout
        if 'libx264' not in encoders or 'libwebp' not in encoders:
            raise SystemExit('ffmpeg lacks libx264 or libwebp; the qualified recipe needs both')
        video(out / 'face.mp4')
        report['face.mp4'] = probe_video(out / 'face.mp4')
        poster(out / 'face.mp4', out / 'face.webp')
        if (out / 'face.webp').stat().st_size > 512 * 1024:
            raise SystemExit('poster is over 512 KiB')
    for name in sorted(p.name for p in out.iterdir() if p.is_file()):
        data = (out / name).read_bytes()
        report.setdefault(name, {})
        report[name].update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    print(json.dumps(report, indent=1, sort_keys=True))


if __name__ == '__main__':
    main()
