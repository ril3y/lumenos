"""Host-only corpus custody and software decode. No target/device probes."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
DIRECTORY = REPO / 'rootfs/overlay/usr/share/lumenos/acceptance/fixtures'
MANIFEST = json.loads((DIRECTORY / 'manifest.json').read_text())
SPEC = importlib.util.spec_from_file_location('hardware_fixture_generator', REPO / 'image/generate-hardware-fixtures.py')
GENERATOR = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(GENERATOR)


class Fixtures(unittest.TestCase):
    def test_exact_small_corpus_and_authored_input_pins(self):
        self.assertEqual(MANIFEST['license'], 'CC0-1.0')
        self.assertEqual(set(MANIFEST['fixtures']), {'h264', 'hevc', 'gc520'})
        for row in MANIFEST['fixtures'].values():
            data = (DIRECTORY / Path(row['path']).name).read_bytes()
            self.assertLess(len(data), 32 * 1024)
            self.assertEqual(len(data), row['bytes'])
            self.assertEqual(hashlib.sha256(data).hexdigest(), row['sha256'])
            raw = GENERATOR.yuv(row['width'], row['height'])
            self.assertEqual(hashlib.sha256(raw).hexdigest(), row['raw_yuv420_sha256'])
            self.assertEqual(len(raw), row['width'] * row['height'] * 3 // 2 * 8)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'optional host software decoder unavailable')
    def test_software_decodes_exact_eight_frames_and_expected_colorimetry(self):
        for key, row in MANIFEST['fixtures'].items():
            with self.subTest(codec=key):
                path = DIRECTORY / Path(row['path']).name
                data = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-count_frames',
                    '-select_streams', 'v:0', '-show_entries',
                    'stream=codec_name,width,height,nb_read_frames,sample_aspect_ratio,pix_fmt,color_space,color_range',
                    '-of', 'json', str(path)], timeout=20))['streams'][0]
                for name in ('width', 'height'):
                    self.assertEqual(data[name], row[name])
                self.assertEqual(data['codec_name'], row['codec'])
                self.assertEqual(data['nb_read_frames'], '8')
                self.assertEqual(data['sample_aspect_ratio'], '1:1')
                self.assertEqual(data['pix_fmt'], 'yuv420p')
                self.assertEqual(data['color_range'], 'tv')
                self.assertEqual(data['color_space'], 'smpte170m')
                # Raw H264 ffprobe stream-rate heuristics report120 even for
                # the existing32-frame corpus. Check actual progressive frame
                # duration, not that container-less stream-rate guess.
                frames = json.loads(subprocess.check_output(['ffprobe', '-v', 'error',
                    '-show_entries', 'frame=duration_time,repeat_pict', '-of', 'json', str(path)],
                    timeout=20))['frames']
                self.assertEqual(len(frames), 8)
                for frame in frames:
                    self.assertAlmostEqual(float(frame['duration_time']), 1 / 60, places=5)
                    self.assertEqual(frame['repeat_pict'], 0)
                decoded = subprocess.check_output(['ffmpeg', '-v', 'error', '-nostdin', '-threads', '1',
                    '-i', str(path), '-f', 'rawvideo', '-pix_fmt', 'yuv420p', '-'], timeout=20)
                self.assertEqual(len(decoded), row['width'] * row['height'] * 3 // 2 * 8)

    @unittest.skipUnless(shutil.which('ffmpeg'), 'optional host encoder unavailable')
    def test_regeneration_identical_under_recorded_encoder(self):
        version = subprocess.check_output(['ffmpeg', '-version'], text=True).splitlines()[0]
        if version != MANIFEST['encoder']:
            self.skipTest('encoder differs from recorded corpus, no byte identity claim')
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'new-corpus'
            GENERATOR.generate(output)
            for row in MANIFEST['fixtures'].values():
                self.assertEqual((output / Path(row['path']).name).read_bytes(),
                                 (DIRECTORY / Path(row['path']).name).read_bytes())


if __name__ == '__main__':
    unittest.main()
