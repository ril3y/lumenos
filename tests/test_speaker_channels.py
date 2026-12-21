"""Mirror 2-way speakers: woofers are on SAI1 data line 1, which carries data only
for a 4-channel stream. These checks keep every playback path 4-channel with the
stereo pair copied to the woofer pair (device-measured 2026-12-21)."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
O = REPO / 'rootfs/overlay/etc'
DROPINS = ('client.conf.d', 'client-rt.conf.d', 'pipewire-pulse.conf.d')


def code(text):
    return '\n'.join(l.split('#', 1)[0] for l in text.splitlines())


class SpeakerChannels(unittest.TestCase):
    def test_wireplumber_speaker_sink_is_four_channel(self):
        text = code((O / 'wireplumber/wireplumber.conf.d/51-lumenos-tas5806.conf').read_text())
        self.assertRegex(text, r'audio\.channels\s*=\s*4\b')
        self.assertRegex(text, r'audio\.position\s*=\s*\[\s*FL FR RL RR\s*\]')
        self.assertNotRegex(text, r'audio\.channels\s*=\s*2\b')

    def test_stereo_is_copied_to_the_woofer_pair_for_every_client_type(self):
        for d in DROPINS:
            with self.subTest(d=d):
                text = code((O / 'pipewire' / d / '60-lumenos-woofers.conf').read_text())
                self.assertRegex(text, r'channelmix\.upmix\s*=\s*true')
                # psd (the default) would send only L-R to the woofers.
                self.assertRegex(text, r'channelmix\.upmix-method\s*=\s*simple')

    def test_dropins_are_in_the_image_profile(self):
        profile = (REPO / 'image/check-image-profile.py').read_text()
        for d in DROPINS:
            self.assertIn(f'"etc/pipewire/{d}/60-lumenos-woofers.conf"', profile)

    def test_alsa_playback_routes_stereo_to_four_channels(self):
        text = code((O / 'asound.conf').read_text())
        dmix = re.search(r'pcm\.mirror_dmix\s*\{(.*?)\n\}', text, re.S).group(1)
        self.assertRegex(dmix, r'channels 4')
        route = re.search(r'pcm\.mirror_speakers\s*\{(.*?)\n\}', text, re.S).group(1)
        self.assertIn('slave.pcm "mirror_dmix"', route)
        table = set(re.findall(r'ttable\.(\d)\.(\d) 1', route))
        self.assertEqual(table, {('0', '0'), ('1', '1'), ('0', '2'), ('1', '3')})
        for name in ('mirror_asym', 'speakers'):
            body = re.search(r'pcm\.%s\s*\{(.*?)\n\}' % name, text, re.S).group(1)
            self.assertIn('"mirror_speakers"', body, name)
            self.assertNotIn('"mirror_dmix"', body, name)

    @unittest.skipUnless(shutil.which('aplay'), 'alsa-utils not installed')
    def test_asound_conf_parses_and_names_speakers(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run(['aplay', '-L'], env={'ALSA_CONFIG_PATH': str(O / 'asound.conf'),
                                 'PATH': '/usr/bin:/bin', 'HOME': tmp}, capture_output=True, text=True)
            self.assertIn('speakers', out.stdout + out.stderr)


if __name__ == '__main__':
    unittest.main()
