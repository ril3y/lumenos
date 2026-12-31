# Boo media

All of Boo's media is made by `make-media.py` in this folder. Nothing is recorded or
downloaded, so there are no third-party rights in it (CC0-1.0, like the demo media). The files
are committed, the same way `services/lumenos-media/assets/` is, so building the package
does not need ffmpeg.

Rebuild them with:

```
python3 -I apps/boo/make-media.py            # all of it (~30 s, needs numpy + ffmpeg)
python3 -I apps/boo/make-media.py --only audio   # sounds only, pure Python
```

Both are deterministic: running them again gives the same bytes (checked by
`tests/test_apps_tooling.py`; the video check runs with `LUMENOS_APPS_MEDIA=1`).

| File | What it is | How it is made | Bytes | sha256 |
|---|---|---|---|---|
| `media/creak.wav` | Creaky door, 3.0 s | A stick-slip pulse train (the rate rises and wobbles in two pushes) through four wooden band-pass resonances (520, 1150, 2350 and 3900 Hz) | 288044 | `5eb41985f92635290aa02d545522d91ebe896e56b948eca581b16c7e87551c5c` |
| `media/whisper.wav` | Whisper, 4.0 s | White noise through three moving vowel formants plus a hiss band, in breath-shaped syllables. No words. | 384044 | `b6b4541ab573f262005643c24a087ccec0254a713006cc001e9d3581007bc938` |
| `media/thunder.wav` | Thunder, 5.0 s | A short band-passed noise crack, then brown noise low-passed twice at 160 Hz under a decaying envelope with random swells | 480044 | `34b606b52b28e460dee3b2dd8843fcf373d6c41afe8d9539fcdbda9df89a3bb9` |
| `media/sting.wav` | Sting, 5.9 s: the sound of the face video | Two low notes a tritone apart (55 and 77.8 Hz, each doubled a few cents off so it beats, with harmonics up to the sixth) and breathy noise around 420 Hz build for four seconds and hold their breath for 60 ms. At 4.25 s, the hit: a band-passed noise crack, a thump falling from 150 to 45 Hz, and four ringing bands (1380, 1955, 2770 and 3920 Hz) that decay over a second | 566444 | `165656e26c742f07ac43e7d20e4468bd452b5f4681dfc6470e369e814234ce08` |
| `media/face.mp4` | Face in the glass, 6.0 s, no sound | A pale cartoon ghost face (round eye sockets, glowing eyes, an "O" mouth) fades in from drifting fog, blinks, its eyes flare, then it rushes at the glass with a soft flash and fades away. Spooky, not gory. Rendered by numpy at 540x960 and scaled to 1080x1920 by ffmpeg | 324810 | `42c021d9bfaaf57a84a378ed6823d700bfb7fad6f46e0834d33ba20bf26da0d3` |
| `media/face.webp` | Poster, 540x960 | The frame at 4.45 s (the rush), libwebp quality 80 | 5800 | `8b89411eefdf2f5cad9ed16598a39fda24ef729105fb8d592b6beee057dfbbd7` |

Sounds are RIFF/WAVE PCM s16le, 48 kHz, mono, peak-normalized to 70% of full scale. Total
media: 2,049,186 bytes.

## The sting and the face

`sting.wav` is the companion sound of `face.mp4` (`"sound": "sting"` in `app.json`): the
Mirror shows the picture muted and plays this sound beside it. Two things tie them together.

- **Length.** A video's sound may never outlast its picture, and the Mirror compares the
  lengths it measures, not the ones declared. The picture is 6.0 s, the sting 5.9 s.
- **The hit.** `RUSH = 4.25` in `make-media.py` is where the face rushes at the glass,
  measured on the committed clip, not read off the timeline in the code:

  ```
  ffmpeg -v error -i apps/boo/media/face.mp4 \
      -vf "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-" -f null -
  ```

  The mean brightness of the picture is 37 at 4.0 s, then climbs: 83 at 4.20 s, 122 at
  4.25 s, 144 at 4.30 s (the highest of the clip), and back to 92 by 4.45 s. The biggest
  change between two frames (+13.5) is at 4.25 s. The hit starts there and its loudest
  sample is at 4.265 s, before the picture is brightest. If the video timeline changes,
  measure again and change `RUSH`.

## Video encoding

The video uses the qualified media-v1 recipe. `X264` in `make-media.py` is a verbatim copy of
the list in `scripts/media/make-demo-assets.py` (High@4.2, CRF 30, GOP 60, BT.601
limited-range VUI through `-x264-params`, bitexact, one thread). As in that script, the MP4 is
encoded straight from the source frames, not remuxed from a raw stream (a remux gets wrong
timestamps). Only the MP4 ships: the Mirror derives the Annex-B stream from it.
`-vf scale=…,setsar=1` is added because the raw frames come from a pipe that has no aspect
ratio, and `-an -map_metadata -1` keeps the file to one video track with no tags.

ffprobe (`ffprobe -count_frames`) on `media/face.mp4`:

```
codec_name=h264
profile=High
level=42
width=1080
height=1920
pix_fmt=yuv420p
sample_aspect_ratio=1:1
r_frame_rate=60/1
avg_frame_rate=60/1
field_order=progressive
color_range=tv
color_space=smpte170m
color_primaries=smpte170m
color_transfer=smpte170m
duration=6.000000
nb_frames=360
nb_read_frames=360
nb_streams=1
```

Made with `ffmpeg version 7.1.3-0+deb13u1` and numpy 2.3.5. `make-media.py` runs the same
checks and stops if any field differs.
