"""image/make-candidate.py on real package-system bundles and the real package-download exporter.

No fake exporter: every candidate here is archived by scripts/package-download.py run as a
subprocess, and the descriptor is bound to the bytes it actually wrote.
"""
import hashlib
import importlib.util
import json
import lzma
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tests'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MC = load('make_candidate', 'image/make-candidate.py')
PKG = load('candidate_package_system', 'scripts/package-system.py')
import test_system_build as TSB  # noqa: E402  (its package-system fixture)
import test_release_slot as TRS  # noqa: E402  (slot fixtures)
COMMIT = TRS.COMMIT
TAG = 'lumenos-candidate-test'


def build_work(work, flavor='release', raw=b'release root ' * 400, commit=COMMIT, clean=True, slot=True):
    """A fresh build-system.sh --work: image/dist, kernel/dist, dist (real package-system), ab-slot."""
    parts = Path(str(work) + '-parts')
    parts.mkdir(parents=True)
    kernel, image = TSB.SystemContracts.fixture(None, parts)
    (image / 'mirror-rootfs.img.xz').write_bytes(lzma.compress(raw, format=lzma.FORMAT_XZ))
    (image / 'rootfs-layout.json').write_text(json.dumps({'schema': 1, 'filesystem': 'ext4', 'bytes': len(raw),
                                                          'block_bytes': 4096, 'sha256': hashlib.sha256(raw).hexdigest()}))
    for name in ('ui-component.json',):
        (image / name).write_text(json.dumps({'version': 'fixture'}))
    components = json.loads((image / 'build-components.json').read_text())
    components.update(image_flavor=flavor, source={'commit': commit, 'tree_clean': clean})
    (image / 'build-components.json').write_text(json.dumps(components))
    (image / 'artifact-manifest.json').unlink()
    (image / 'artifact-manifest.json').write_text(json.dumps({'artifacts': [
        {'name': p.name, 'sha256': PKG.digest(p)} for p in sorted(image.iterdir())]}))
    work.mkdir(parents=True)
    (work / 'kernel').mkdir()
    (work / 'image').mkdir()
    shutil.move(kernel, work / 'kernel/dist')
    shutil.move(image, work / 'image/dist')
    PKG.package(work / 'kernel/dist', work / 'image/dist', work / 'dist')
    if slot:
        TRS.kernel_fixture(work / 'ab-kernel/dist')

        def run(rootfs, rootfs_sha256, kernel_dist, tag, out):
            TRS.write_slot(Path(out), tag, TRS.KVER, rootfs_sha256, commit)
        with mock.patch.object(TRS.R, 'check_kernel'), mock.patch.object(TRS.R, 'check_control_pins'), \
                mock.patch.object(TRS.R, 'run_build_slot', side_effect=run):
            TRS.R.build(work / 'image/dist', work / 'ab-kernel/dist', TAG, work / 'ab-slot',
                        work / 'ab-slot-build.json', expect_commit=commit)
    return work


class MakeCandidate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.work = build_work(self.tmp / 'work')
        self.out = self.tmp / 'out'

    def make(self, work=None, **kw):
        return MC.make(work or self.work, self.out, kw.pop('tag', None), 'ril3y/lumenos',
                       kw.pop('commit', COMMIT), **kw)

    def test_fresh_candidate_keeps_the_strict_shape_and_binds_the_archive(self):
        result = self.make()
        d = json.loads((self.out / 'candidate-descriptor.json').read_text())
        self.assertEqual(set(d), {'archive', 'boot', 'github', 'hardware_qualified', 'kernel_release', 'kind',
                                  'parent_rootfs_sha256', 'receipts', 'release_manifest_sha256', 'rootfs',
                                  'schema', 'scope', 'source_commit'})
        self.assertIsNone(d['parent_rootfs_sha256'])
        self.assertEqual(set(d['receipts']), set(MC.RECEIPTS))
        self.assertEqual(set(d['rootfs']), {'bytes', 'sha256', 'xz_bytes', 'xz_sha256'})
        self.assertEqual((d['github']['published'], d['hardware_qualified'], d['source_commit'], d['github']['tag']),
                         (False, False, COMMIT, TAG))
        archive = self.out / d['github']['asset']
        self.assertEqual(d['archive'], {'bytes': archive.stat().st_size,
                                        'sha256': hashlib.sha256(archive.read_bytes()).hexdigest()})
        with tarfile.open(archive) as tar:
            member = tar.extractfile('image/mirror-rootfs.img.xz').read()
        self.assertEqual(hashlib.sha256(member).hexdigest(), d['rootfs']['xz_sha256'])
        self.assertEqual(result['candidate_descriptor_sha256'],
                         hashlib.sha256((self.out / 'candidate-descriptor.json').read_bytes()).hexdigest())

    def test_slot_set_is_a_sibling_descriptor_pinned_by_sha(self):
        result = self.make()
        ab = json.loads((self.out / 'ab-slot-descriptor.json').read_text())
        d = json.loads((self.out / 'candidate-descriptor.json').read_text())
        self.assertEqual((ab['kind'], ab['layout'], ab['hardware_qualified']), ('lumenos-ab-slot-candidate', 'ab-1', False))
        self.assertEqual(ab['candidate'], {'repository': 'ril3y/lumenos', 'tag': TAG, 'asset': d['github']['asset'],
                                           'archive_sha256': d['archive']['sha256'],
                                           'release_manifest_sha256': d['release_manifest_sha256'],
                                           'rootfs_sha256': d['rootfs']['sha256'], 'source_commit': COMMIT})
        self.assertEqual(ab['slot']['source_rootfs_sha256'], d['rootfs']['sha256'])
        self.assertTrue(ab['slot']['kernel_release'].endswith('-ab1'))
        self.assertEqual(sorted(p.name for p in (self.out / 'ab-slot').iterdir()),
                         sorted(MC.SLOT_FILES + ('slot.json',)))
        raw = (self.out / 'ab-slot/slot.json').read_bytes()
        self.assertEqual(ab['slot']['slot_json'], {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
        for name, row in ab['slot']['files'].items():
            self.assertEqual(MC.record(self.out / 'ab-slot' / name), row)
        receipt = (self.out / 'ab-slot-build.json').read_bytes()
        self.assertEqual(ab['receipt']['sha256'], hashlib.sha256(receipt).hexdigest())
        self.assertEqual(result['ab_slot_descriptor_sha256'],
                         hashlib.sha256((self.out / 'ab-slot-descriptor.json').read_bytes()).hexdigest())

    def test_mixed_tree_refused_after_the_real_exporter_accepts_it(self):
        # dist/ is a self-consistent DEBUG bundle B; image/dist holds release receipts A.
        other = build_work(self.tmp / 'debug', flavor='debug', raw=b'debug root ' * 500, slot=False)
        shutil.rmtree(self.work / 'dist')
        shutil.copytree(other / 'dist', self.work / 'dist')
        # The exporter alone accepts B: its own manifest is internally consistent.
        probe = self.tmp / 'probe'
        probe.mkdir()
        ok = subprocess.run([sys.executable, '-I', str(REPO / 'scripts/package-download.py'), '--bundle',
                             str(self.work / 'dist'), '--archive', str(probe / 'b.tar'), '--repository',
                             'ril3y/lumenos', '--tag', TAG], capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        with self.assertRaisesRegex(ValueError, 'mixed or stale bundle'):
            self.make()
        self.assertFalse(self.out.exists())

    def test_stale_bundle_with_one_changed_receipt_refused(self):
        bundle = self.work / 'dist'
        path = bundle / 'image/ui-component.json'
        path.write_text(json.dumps({'version': 'older'}))
        manifest = json.loads((bundle / 'release-manifest.json').read_text())
        manifest['files']['image/ui-component.json'] = PKG.digest(path)
        (bundle / 'release-manifest.json').write_text(json.dumps(manifest, sort_keys=True, indent=2) + '\n')
        with self.assertRaisesRegex(ValueError, r"mixed or stale bundle.*ui-component\.json"):
            self.make()
        self.assertFalse(self.out.exists())

    def test_source_commit_must_be_the_recorded_clean_build_commit(self):
        with self.assertRaisesRegex(ValueError, 'not --source-commit'):
            self.make(commit='f' * 40)
        dirty = build_work(self.tmp / 'dirty', clean=False, slot=False)
        with self.assertRaisesRegex(ValueError, 'modified checkout'):
            self.make(work=dirty, with_slot=False, tag=TAG)
        with self.assertRaisesRegex(ValueError, '40 lowercase hex'):
            self.make(commit='HEAD')
        self.assertFalse(self.out.exists())

    def test_slot_must_be_present_or_explicitly_omitted(self):
        bare = build_work(self.tmp / 'bare', slot=False)
        with self.assertRaisesRegex(ValueError, 'no A/B slot'):
            self.make(work=bare)
        with self.assertRaisesRegex(ValueError, 'fixed --tag'):
            self.make(work=bare, with_slot=False)
        self.make(work=bare, with_slot=False, tag=TAG)
        self.assertFalse((self.out / 'ab-slot-descriptor.json').exists())

    def test_slot_refusals(self):
        slot = self.work / 'ab-slot'
        with self.assertRaisesRegex(ValueError, 'differs from candidate tag'):
            self.make(tag='lumenos-other')
        original = (slot / 'root.img').read_bytes()
        (slot / 'root.img').write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'root.img does not match'):
            self.make()
        (slot / 'root.img').write_bytes(original)
        receipt = json.loads((self.work / 'ab-slot-build.json').read_text())
        for key, value, message in (('rootfs', {**receipt['rootfs'], 'xz_sha256': '0' * 64}, 'another compressed rootfs'),
                                    ('image_flavor', 'debug', "'debug' image"),
                                    ('source_commit', 'e' * 40, 'not built from')):
            with self.subTest(key=key):
                (self.work / 'ab-slot-build.json').write_text(json.dumps({**receipt, key: value}))
                with self.assertRaisesRegex(ValueError, message):
                    self.make()
        self.assertFalse(self.out.exists())

    def test_derived_debug_and_unexpanded_images_refused(self):
        image = self.work / 'image/dist'
        (image / 'offline-rootfs-derivation.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'derived build'):
            self.make()
        (image / 'offline-rootfs-derivation.json').unlink()
        components = json.loads((image / 'build-components.json').read_text())
        (image / 'build-components.json').write_text(json.dumps({**components, 'image_flavor': 'debug'}))
        with self.assertRaisesRegex(ValueError, 'release-flavor'):
            self.make()
        (image / 'build-components.json').write_text(json.dumps(components))
        layout = json.loads((image / 'rootfs-layout.json').read_text())
        (image / 'rootfs-layout.json').write_text(json.dumps({**layout, 'sha256': '0' * 64}))
        with self.assertRaisesRegex(ValueError, 'does not expand'):
            self.make()

    def test_command_line(self):
        self.out.mkdir()
        self.assertEqual(MC.main(['--build', str(self.work), '--out', str(self.out), '--source-commit', COMMIT]), 1)
        self.out.rmdir()
        self.assertEqual(MC.main(['--build', str(self.work), '--out', str(self.out), '--source-commit', COMMIT]), 0)
        self.assertTrue((self.out / 'ab-slot-descriptor.json').is_file())


if __name__ == '__main__':
    unittest.main()
