"""Emitted-stream metadata regression for every shipped H.264 clip (host-only, no device).

The GC520 player refuses anything that is not 60/1 fps with explicit BT.601 limited range,
and the Hantro fallback must get every frame. These checks read what the shipped bytes
actually say, not what a generator meant to write:
  - ffprobe stream fields: codec, size, pix_fmt, color_range=tv, primaries/transfer/matrix
    smpte170m, decoded frame count;
  - the SPS VUI itself (ffmpeg trace_headers): full_range=0, primaries/transfer/matrix 6,
    timing time_scale / (2 * num_units_in_tick) == 60 and frame_mbs_only (progressive);
  - timing: per-frame duration 1/60 s for raw Annex-B (ffprobe's raw r_frame_rate is a
    field-rate guess, 120/1, and is deliberately not asserted); for MP4, avg_frame_rate
    60/1 and duration 12.000 s from the container.
Skips cleanly when ffprobe/ffmpeg are absent.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

REPO = Path(__file__).resolve().parents[1]
ASSETS = REPO / 'services/lumenos-media/assets'
FIXTURES = REPO / 'rootfs/overlay/usr/share/lumenos/acceptance/fixtures'
HAVE_TOOLS = bool(shutil.which('ffprobe') and shutil.which('ffmpeg'))


def clips():
    """(path, width, height, frames) for every shipped H.264 clip."""
    manifest = json.loads((FIXTURES / 'manifest.json').read_text())
    by_name = {Path(row['path']).name: row for row in manifest['fixtures'].values()}
    out = [(ASSETS / 'demo-video.h264', 1080, 1920, 720), (ASSETS / 'demo-video.mp4', 1080, 1920, 720)]
    for path in sorted(FIXTURES.glob('*.h264')):
        row = by_name[path.name]
        out.append((path, row['width'], row['height'], row['frames']))
    return out


def probe(path, entries, *extra):
    return json.loads(subprocess.check_output(
        ['ffprobe', '-v', 'error', *extra, '-select_streams', 'v:0', '-show_entries', entries,
         '-of', 'json', str(path)], timeout=300))


def sps_fields(path):
    """Fields of the first SPS, read by ffmpeg's trace_headers bitstream filter."""
    log = subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'trace', '-i', str(path), '-map', '0:v:0',
                          '-frames:v', '1', '-c', 'copy', '-bsf:v', 'trace_headers', '-f', 'null', '-'],
                         capture_output=True, text=True, timeout=60, check=True).stderr
    fields = {}
    for name in ('video_full_range_flag', 'colour_primaries', 'transfer_characteristics',
                 'matrix_coefficients', 'num_units_in_tick', 'time_scale', 'fixed_frame_rate_flag',
                 'frame_mbs_only_flag', 'timing_info_present_flag'):
        match = re.search(r'\]\s+\d+\s+' + name + r'\s+[01]+ = (\d+)', log)
        fields[name] = int(match.group(1)) if match else None
    return fields


@unittest.skipUnless(HAVE_TOOLS, 'ffprobe/ffmpeg unavailable on this host')
class EmittedStreams(unittest.TestCase):
    def test_shipped_set_is_complete(self):
        names = {path.name for path, *_ in clips()}
        self.assertTrue({'demo-video.h264', 'demo-video.mp4', 'gc520-portrait-8.h264'} <= names, names)

    def test_stream_colorimetry_size_and_frame_count(self):
        for path, width, height, frames in clips():
            with self.subTest(clip=path.name):
                s = probe(path, 'stream=codec_name,width,height,pix_fmt,color_range,color_primaries,'
                                'color_transfer,color_space,nb_read_frames', '-count_frames')['streams'][0]
                self.assertEqual((s['codec_name'], s['width'], s['height'], s['pix_fmt']),
                                 ('h264', width, height, 'yuv420p'))
                self.assertEqual((s['color_range'], s['color_primaries'], s['color_transfer'], s['color_space']),
                                 ('tv', 'smpte170m', 'smpte170m', 'smpte170m'))
                self.assertEqual(int(s['nb_read_frames']), frames)

    def test_gc520_inputs_are_portrait_1080x1920(self):
        for path, width, height, _ in clips():
            if path.name in ('demo-video.h264', 'gc520-portrait-8.h264'):
                self.assertEqual((width, height), (1080, 1920), path.name)

    def test_sps_signals_bt601_limited_range_and_60fps_progressive(self):
        for path, *_ in clips():
            with self.subTest(clip=path.name):
                sps = sps_fields(path)
                self.assertEqual((sps['video_full_range_flag'], sps['colour_primaries'],
                                  sps['transfer_characteristics'], sps['matrix_coefficients']), (0, 6, 6, 6))
                # fixed_frame_rate_flag is not required: libx264 writes 0 for the demo video
                # (lavfi input), which played 720/720 on glass; cadence is checked per frame.
                self.assertEqual((sps['timing_info_present_flag'], sps['frame_mbs_only_flag']), (1, 1))
                self.assertEqual(sps['time_scale'] / (2 * sps['num_units_in_tick']), 60)

    def test_raw_annexb_frame_timing(self):
        for path, _, _, frames in clips():
            if path.suffix != '.h264':
                continue
            with self.subTest(clip=path.name):
                rows = probe(path, 'frame=duration_time,repeat_pict')['frames']
                self.assertEqual(len(rows), frames)
                for row in rows:
                    self.assertAlmostEqual(float(row['duration_time']), 1 / 60, places=5)
                    self.assertEqual(row['repeat_pict'], 0)

    def test_fallback_mp4_container_timing(self):
        s = probe(ASSETS / 'demo-video.mp4', 'stream=avg_frame_rate,r_frame_rate,duration,nb_frames')['streams'][0]
        self.assertEqual((s['avg_frame_rate'], s['r_frame_rate'], int(s['nb_frames'])), ('60/1', '60/1', 720))
        self.assertAlmostEqual(float(s['duration']), 12.0, places=3)

    def test_fallback_decodes_the_same_frames_as_the_gc520_stream(self):
        def hashes(path):
            out = subprocess.check_output(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path),
                                           '-f', 'framemd5', '-'], text=True, timeout=300)
            return [line.rsplit(',', 1)[1].strip() for line in out.splitlines() if line and line[0] != '#']
        raw, mp4 = hashes(ASSETS / 'demo-video.h264'), hashes(ASSETS / 'demo-video.mp4')
        self.assertEqual(len(raw), 720)
        self.assertEqual(raw, mp4)


if __name__ == '__main__':
    unittest.main()
