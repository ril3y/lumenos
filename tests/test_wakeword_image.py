"""lumenos-wakeword in the image: installed but OFF, microphone default-deny, models verified,
and owner enablement fails closed while the protected indicator adapter does not exist.

Staged temp roots and fakes only: no microphone, no chroot, no Mirror."""
import getpass
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wakeword_support import HAVE_NUMPY, HAVE_RUNTIME, REPO, SERVICE, WAKEWORD_ROOT, WAKEWORD_RUNTIME, load_tool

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
                PREP.install(root, src, ('onnx',), WAKEWORD_RUNTIME)
            self.assertEqual(list(Path(root).iterdir()), [], 'nothing may be staged without models')

    def test_wrong_model_bytes_fail_before_any_write(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as root:
            fake_models(src)
            with self.assertRaisesRegex(PREP.PrepareError, 'does not match'):
                PREP.install(root, src, ('onnx',), WAKEWORD_RUNTIME)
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


@unittest.skipUnless(HAVE_MODELS and HAVE_RUNTIME, 'model sources or runtime wheel not found')
class StagedRootTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.receipt = PREP.install(self.root, WAKEWORD_ROOT, ('onnx',), WAKEWORD_RUNTIME)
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

    def test_profile_inventory_accepts_the_locked_empty_wheel_files(self):
        """build7 failed here: the real wheel has empty __init__.py members, which the image
        inventory refused although the component validator had pinned them at 0 bytes."""
        records = PROFILE.wakeword_files(self.root, self.receipt)
        self.assertEqual({r['path'] for r in records}, set(self.receipt['files']))
        empty = [r['path'] for r in records if r['bytes'] == 0]
        self.assertTrue(empty)
        self.assertTrue(all('/vendor/' in name for name in empty))
        # A receipt that claims bytes for an empty file is still refused.
        name = empty[0]
        forged = dict(self.receipt, files=dict(self.receipt['files'], **{name: dict(self.receipt['files'][name], bytes=1)}))
        with self.assertRaisesRegex(ValueError, 'missing/empty'):
            PROFILE.wakeword_files(self.root, forged)
        # Other components keep the non-empty rule.
        with self.assertRaisesRegex(ValueError, 'missing/empty'):
            PROFILE.file_record(self.root, name)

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

    def restage(self, name, text):
        """Replace a staged file's bytes and make the receipt agree (the receipt-forging attack)."""
        path = self.root / name
        mode = self.receipt['files'][name]['mode']
        path.unlink()
        path.write_bytes(text.encode())
        path.chmod(mode)
        return dict(self.receipt['files'][name], bytes=len(text.encode()),
                    sha256=hashlib.sha256(text.encode()).hexdigest())

    def test_edited_config_with_forged_receipt_refused(self):
        """code-lulu edb9400 HOLD: flip config.py's required_for_listening default to False,
        update the receipt bytes/sha and relabel its source; validate must refuse, whatever
        the label says, and never report the indicator-required policy."""
        name = 'opt/lumenos/wakeword/lumenos_wakeword/config.py'
        text = (self.root / name).read_text()
        self.assertIn("'required_for_listening': True", text)
        forged = self.restage(name, text.replace("'required_for_listening': True",
                                                 "'required_for_listening': False", 1))
        for label in ('edited', '', None, 'services/lumenos-wakeword/lumenos_wakeword/config.py'):
            with self.subTest(source=label):
                record = dict(forged, source=label)
                if label is None:
                    del record['source']
                self.receipt['files'][name] = record
                with self.assertRaisesRegex(ValueError, 'source'):
                    self.validate()
                with self.assertRaisesRegex(ValueError, 'source'):
                    PROFILE.wakeword_activation(self.root, self.receipt, owner=self.owner)

    def test_any_edited_source_file_with_forged_receipt_refused(self):
        for name, record in sorted(self.receipt['files'].items()):
            if '/models/' in name and name.endswith(('.onnx', '.tflite')) or '/vendor/' in name:
                continue  # lock-pinned bytes, covered below
            with self.subTest(name=name):
                original = (self.root / name).read_bytes()
                self.receipt['files'][name] = self.restage(name, original.decode() + '\n# edited\n')
                with self.assertRaisesRegex(ValueError, 'source'):
                    self.validate()
                (self.root / name).unlink()
                (self.root / name).write_bytes(original)
                (self.root / name).chmod(record['mode'])
                self.receipt['files'][name] = record
        self.assertEqual(self.validate()['state'], 'installed-off')

    def test_vendored_runtime_is_pinned_and_tampering_refused(self):
        rlock = json.loads((REPO / 'build/locks/wakeword-runtime.json').read_text())
        vendor = {n for n in self.receipt['files'] if '/vendor/' in n}
        self.assertEqual(vendor, {PREP.VENDOR + '/' + n for n in rlock['files']})
        self.assertTrue((self.root / PREP.VENDOR / 'onnxruntime/__init__.py').is_file())
        self.assertFalse((self.root / PREP.VENDOR / 'bin').exists())
        self.assertEqual(self.receipt['runtime_lock_sha256'],
                         hashlib.sha256((REPO / 'build/locks/wakeword-runtime.json').read_bytes()).hexdigest())
        name = PREP.VENDOR + '/onnxruntime/__init__.py'
        record = self.receipt['files'][name]
        original = (self.root / name).read_bytes()
        self.receipt['files'][name] = self.restage(name, original.decode() + '\n# edited\n')
        with self.assertRaisesRegex(ValueError, 'pin'):
            self.validate()
        (self.root / name).unlink(); (self.root / name).write_bytes(original); (self.root / name).chmod(record['mode'])
        self.receipt['files'][name] = record
        forged = dict(self.receipt, runtime_lock_sha256='0' * 64)
        with self.assertRaisesRegex(ValueError, 'wakeword-runtime.json'):
            PREP.validate(self.root, forged, owner=self.owner)
        self.assertEqual(self.validate()['state'], 'installed-off')

    def test_extra_entries_in_the_app_tree_refused(self):
        """The launcher's own directory and vendor/ precede dist-packages on sys.path: an
        unpinned file there would be imported. Receipt edits cannot authorize it."""
        app, vendor = self.root / PREP.APP, self.root / PREP.VENDOR
        cases = (
            ('file', vendor / 'numpy.py', 'unexpected file'),
            ('file', app / 'numpy.py', 'unexpected file'),
            ('file', vendor / 'onnxruntime/__pycache__/__init__.cpython-313.pyc', 'unexpected'),
            ('file', app / 'lumenos_wakeword/__pycache__/engine.cpython-313.pyc', 'unexpected'),
            ('dir', vendor / 'sitecustomize', 'unexpected directory'),
            ('link', vendor / 'numpy', 'non-regular'),
            ('link', app / 'lumenos_wakeword/extra.py', 'non-regular'),
            ('fifo', vendor / 'pipe', 'non-regular'),
        )
        for kind, path, message in cases:
            with self.subTest(path=str(path.relative_to(self.root)), kind=kind):
                made = []
                for parent in reversed(path.parents):
                    if not parent.exists():
                        parent.mkdir(); made.append(parent)
                if kind == 'file':
                    path.write_bytes(b'SENTINEL = 1\n'); path.chmod(0o644)
                elif kind == 'dir':
                    path.mkdir()
                elif kind == 'link':
                    path.symlink_to('/usr/lib/python3/dist-packages')
                else:
                    os.mkfifo(path)
                rel = str(path.relative_to(self.root))
                forged = dict(self.receipt, files=dict(self.receipt['files'], **{rel: {
                    'source': 'wheel:x', 'mode': 0o644, 'bytes': 13,
                    'sha256': hashlib.sha256(b'SENTINEL = 1\n').hexdigest()}}))
                try:
                    with self.assertRaisesRegex(ValueError, message):
                        self.validate()
                    with self.assertRaises(ValueError):
                        PREP.validate(self.root, forged, owner=self.owner)
                finally:
                    path.rmdir() if kind == 'dir' else path.unlink()
                    for parent in reversed(made):
                        parent.rmdir()
        self.assertEqual(self.validate()['state'], 'installed-off')

    def test_relabelled_or_remoded_receipt_records_refused(self):
        exe = 'opt/lumenos/wakeword/lumenos-wakeword'
        model = 'opt/lumenos/wakeword/models/hey_lumen.onnx'
        for name, change in ((exe, {'source': 'models:' + LOCK['wakeword_models']['hey_lumen']['onnx']['source']}),
                             (model, {'source': 'services/lumenos-wakeword/README.md'}),
                             (model, {'source': 'edited'}),
                             (exe, {'mode': 0o644}),
                             (model, {'mode': 0o755})):
            with self.subTest(name=name, change=change):
                record = self.receipt['files'][name]
                self.receipt['files'][name] = dict(record, **change)
                with self.assertRaises(ValueError):
                    self.validate()
                self.receipt['files'][name] = record
        self.assertEqual(self.validate()['state'], 'installed-off')

    def test_ungated_unit_refused(self):
        """Test-only canonical source whose unit lost a gate: bytes match source and receipt,
        so only the gate check can refuse it."""
        with tempfile.TemporaryDirectory() as d:
            canonical = Path(d) / 'lumenos-wakeword'
            shutil.copytree(SERVICE, canonical, ignore=shutil.ignore_patterns('__pycache__'))
            unit = canonical / 'lumenos-wakeword.service'
            text = unit.read_text()
            self.assertIn('ConditionPathExists=/etc/lumenos/sensors/enable-wakeword\n', text)
            unit.write_text(text.replace('ConditionPathExists=/etc/lumenos/sensors/enable-wakeword\n', ''))
            with tempfile.TemporaryDirectory() as r, mock.patch.object(PREP, 'SRC', canonical):
                root = Path(r)
                receipt = PREP.install(root, WAKEWORD_ROOT, ('onnx',), WAKEWORD_RUNTIME)
                dropin = root / PREP.PRIVACY_DROPIN
                dropin.parent.mkdir(parents=True)
                dropin.write_text('[Unit]\nConditionPathExists=/etc/lumenos/privacy/microphone-allowed\n')
                with self.assertRaisesRegex(ValueError, 'gates'):
                    PREP.validate(root, receipt, owner=self.owner)

    def test_ungated_unit_against_real_source_refused(self):
        name = PREP.UNIT_PATH
        text = (self.root / name).read_text().replace('ConditionPathExists=/etc/lumenos/sensors/enable-wakeword\n', '')
        self.receipt['files'][name] = self.restage(name, text)
        with self.assertRaisesRegex(ValueError, 'source'):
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
