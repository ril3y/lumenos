"""lumenos-wakeword in the image: installed but OFF, microphone default-deny, models verified,
and owner enablement fails closed while the protected indicator adapter does not exist.

Staged temp roots and fakes only: no microphone, no chroot, no Mirror."""
import getpass
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wakeword_support import HAVE_NUMPY, REPO, SERVICE, WAKEWORD_ROOT, load_tool

PREP = load_tool('prepare_wakeword_image', REPO / 'image/prepare-wakeword.py')
PROFILE = load_tool('check_image_profile_wakeword', REPO / 'image/check-image-profile.py')
LOCK = json.loads((SERVICE / 'models.lock.json').read_text())
HAVE_MODELS = (WAKEWORD_ROOT / LOCK['wakeword_models']['hey_lumen']['onnx']['source']).is_file()


def fake_models(folder, runtimes=('onnx',)):
    """A model source whose bytes cannot match the lock (used for refusal paths)."""
    for entry in PREP.model_plan(LOCK, runtimes).values():
        target = Path(folder) / entry['source']
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'\0' * 16)


class ModelSourceTests(unittest.TestCase):
    def test_missing_model_source_fails_loudly(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(PREP.PrepareError, 'missing'):
                PREP.install(root, src, ('onnx',))
            self.assertEqual(list(Path(root).iterdir()), [], 'nothing may be staged without models')

    def test_wrong_model_bytes_fail_before_any_write(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as root:
            fake_models(src)
            with self.assertRaisesRegex(PREP.PrepareError, 'does not match'):
                PREP.install(root, src, ('onnx',))
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_listening_policy_requires_the_indicator(self):
        self.assertIs(PREP.listening_policy(), True)


class BuildWiringTests(unittest.TestCase):
    """build-image.sh stages the component from an explicit, verified model directory only."""

    def setUp(self):
        self.script = (REPO / 'image/build-image.sh').read_text()

    def block(self, tag):
        start = self.script.index('# >>> wakeword %s' % tag)
        return self.script[start:self.script.index('# <<< wakeword %s' % tag)]

    def test_models_input_is_required_and_verified_before_debootstrap(self):
        early = self.block('inputs')
        self.assertIn('LUMENOS_WAKEWORD_MODELS', early)
        self.assertIn('--verify-models', early)
        self.assertIn('exit 2', early)
        self.assertLess(self.script.index('# >>> wakeword inputs'), self.script.index('debootstrap --arch'))

    def test_stage_block_installs_off_and_runs_sysusers(self):
        stage = self.block('stage')
        self.assertIn('prepare-wakeword.py', stage)
        self.assertIn('--models-source "$WAKEWORD_MODELS"', stage)
        self.assertIn('--runtime onnx', stage)
        self.assertIn('systemd-sysusers /usr/lib/sysusers.d/lumenos-wakeword.conf', stage)
        self.assertNotIn('systemctl enable', stage)
        self.assertNotIn('enable-wakeword', stage)
        # after control (whose drop-in gates the microphone), before the profile check
        self.assertLess(self.script.index('prepare-control.py'), self.script.index('# >>> wakeword stage'))
        self.assertLess(self.script.index('# >>> wakeword stage'), self.script.index('check-image-profile.py" root'))

    def test_profile_and_checksums_cover_the_receipt(self):
        self.assertIn('--wakeword-component "$OUT/wakeword-component.json"', self.script)
        self.assertIn('wakeword-component.json', self.block('sums'))
        self.assertIn('required-wakeword-packages.txt', self.script)
        enable = self.script[self.script.index('in_root systemctl enable mirror-firstboot'):]
        enable = enable[:enable.index('\n\n')]
        self.assertNotIn('wakeword', enable)

    def test_container_and_system_builds_forward_the_models(self):
        container = (REPO / 'scripts/build-in-container.sh').read_text()
        self.assertIn('LUMENOS_WAKEWORD_MODELS=/inputs/wakeword-models', container)
        self.assertIn('dst=/inputs/wakeword-models,readonly', container)
        system = (REPO / 'scripts/build-system.sh').read_text()
        self.assertIn('--wakeword-models', system)


@unittest.skipUnless(HAVE_MODELS, 'model sources not found under %s' % WAKEWORD_ROOT)
class StagedRootTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.receipt = PREP.install(self.root, WAKEWORD_ROOT, ('onnx',))
        dropin = self.root / PREP.PRIVACY_DROPIN
        dropin.parent.mkdir(parents=True)
        dropin.write_text('[Unit]\nConditionPathExists=/etc/lumenos/privacy/microphone-allowed\n')
        self.owner = os.getuid()

    def validate(self):
        return PREP.validate(self.root, self.receipt, owner=self.owner)

    def test_receipt_records_models_and_off_policy(self):
        r = self.receipt
        self.assertEqual(r['state'], 'installed-off')
        self.assertIs(r['models_present'], True)
        self.assertEqual(r['runtimes'], ['onnx'])
        self.assertIs(r['listening_requires_indicator'], True)
        self.assertEqual(r['microphone_default'], 'deny')
        self.assertIs(r['unit_enabled'], False)
        self.assertFalse(any(n.endswith('.tflite') for n in r['files']))
        self.assertEqual(self.validate()['state'], 'installed-off')

    def test_profile_records_the_component(self):
        result = PROFILE.wakeword_activation(self.root, self.receipt, owner=self.owner)
        self.assertEqual(result['state'], 'installed-off')

    def test_enabled_unit_refused(self):
        wants = self.root / 'etc/systemd/system/multi-user.target.wants'
        wants.mkdir(parents=True)
        (wants / 'lumenos-wakeword.service').symlink_to('/etc/systemd/system/lumenos-wakeword.service')
        with self.assertRaisesRegex(ValueError, 'enabled at boot'):
            self.validate()

    def test_config_marker_or_mic_allow_refused(self):
        for name in ('etc/lumenos/wakeword.json', 'etc/lumenos/sensors/enable-wakeword',
                     'etc/lumenos/privacy/microphone-allowed'):
            with self.subTest(name=name):
                path = self.root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('x\n')
                with self.assertRaisesRegex(ValueError, 'ship off'):
                    self.validate()
                path.unlink()

    def test_wrong_mode_or_bytes_refused(self):
        exe = self.root / 'opt/lumenos/wakeword/lumenos-wakeword'
        exe.chmod(0o775)
        with self.assertRaisesRegex(ValueError, 'mode'):
            self.validate()
        exe.chmod(0o755)
        model = self.root / 'opt/lumenos/wakeword/models/hey_lumen.onnx'
        data = bytearray(model.read_bytes())
        data[10] ^= 1
        model.write_bytes(bytes(data))
        with self.assertRaisesRegex(ValueError, 'differs'):
            self.validate()

    def test_missing_model_or_gate_refused(self):
        (self.root / 'opt/lumenos/wakeword/models/melspectrogram.onnx').unlink()
        with self.assertRaises((ValueError, OSError)):
            self.validate()

    def test_missing_privacy_dropin_refused(self):
        (self.root / PREP.PRIVACY_DROPIN).unlink()
        with self.assertRaisesRegex(ValueError, 'privacy'):
            self.validate()

    def test_ungated_unit_refused(self):
        unit = self.root / PREP.UNIT_PATH
        text = unit.read_text().replace('ConditionPathExists=/etc/lumenos/sensors/enable-wakeword\n', '')
        unit.chmod(0o644)
        unit.unlink()
        unit.write_text(text)
        unit.chmod(0o644)
        self.receipt['files'][PREP.UNIT_PATH] = dict(self.receipt['files'][PREP.UNIT_PATH],
                                                      bytes=len(text.encode()),
                                                      sha256=__import__('hashlib').sha256(text.encode()).hexdigest(),
                                                      source='edited')
        with self.assertRaisesRegex(ValueError, 'gates'):
            self.validate()

    def test_receipt_without_models_refused(self):
        self.receipt['models_present'] = False
        with self.assertRaisesRegex(ValueError, 'without its models'):
            self.validate()


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class EnablementFailsClosedTests(unittest.TestCase):
    """Owner turns Wake word on (marker + config present) while control's protected indicator
    adapter is unfinished: the daemon must refuse before the microphone is opened."""

    def test_no_adapter_socket_refuses_to_listen(self):
        from lumenos_wakeword import daemon
        with tempfile.TemporaryDirectory() as d:
            cfg = json.loads((SERVICE / 'wakeword.example.json').read_text())
            cfg['indicator'] = {'socket': str(Path(d) / 'absent.sock'), 'peer_user': getpass.getuser()}
            path = Path(d) / 'wakeword.json'
            path.write_text(json.dumps(cfg))

            def no_capture(*a, **k):
                raise AssertionError('microphone opened without a protected indicator')
            with mock.patch.object(daemon.WakeWordEngine, 'from_config', return_value=object()), \
                    mock.patch.object(daemon, 'ProcessCapture', no_capture):
                self.assertEqual(daemon.main(['--config', str(path)]), 3)

    def test_example_cannot_ship_the_bypass(self):
        from lumenos_wakeword import config
        cfg = config.loads((SERVICE / 'wakeword.example.json').read_bytes())
        self.assertIs(cfg['indicator']['required_for_listening'], True)


if __name__ == '__main__':
    unittest.main()
