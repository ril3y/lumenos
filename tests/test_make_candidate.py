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
import struct
import subprocess
import sys
import re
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
ROOTFS = load('candidate_rootfs_receipt_test', 'image/rootfs-receipt.py')
import test_system_build as TSB  # noqa: E402  (its package-system fixture)
import test_release_slot as TRS  # noqa: E402  (slot fixtures)
COMMIT = TRS.COMMIT
TAG = 'lumenos-candidate-test'
REAL_COMMITTED_BLOB = MC.committed_blob


def fixture_blob(commit, name):
    """The fixture source commit (not a real object) stands for this working tree."""
    return (REPO / name).read_bytes() if commit == COMMIT else None


MC.committed_blob = fixture_blob   # every fixture candidate; the real lookup is tested below


def ext4_image(blocks=4, block=4096, fill=b'release root '):
    """A realistic rootfs stand-in: whole blocks, an ext4 superblock (magic, log block size,
    block count) at offset 1024, as image/rootfs-receipt.py reads it."""
    data = bytearray((fill * (blocks * block // len(fill) + 1))[:blocks * block])
    data[1024:2048] = bytes(1024)
    struct.pack_into('<I', data, 1024 + 4, blocks)
    struct.pack_into('<I', data, 1024 + 24, (block // 1024).bit_length() - 1)
    data[1024 + 56:1024 + 58] = b'\x53\xef'
    return bytes(data)


def refresh_artifacts(image):
    """Re-record artifact-manifest.json after a fixture edit (a self-consistent image/dist)."""
    (image / 'artifact-manifest.json').unlink()
    (image / 'artifact-manifest.json').write_text(json.dumps({'artifacts': [
        {'name': p.name, 'sha256': PKG.digest(p)} for p in sorted(image.iterdir())]}))


def repackage(work, slot=True):
    """Regenerate dist/ from the current image/dist (real package-system), as a build would."""
    shutil.rmtree(work / 'dist', ignore_errors=True)
    if slot:
        PKG.package(work / 'kernel/dist', work / 'image/dist', work / 'dist',
                    work / 'ab-slot', work / 'ab-slot-build.json')
    else:
        PKG.package(work / 'kernel/dist', work / 'image/dist', work / 'dist')


def build_work(work, flavor='release', raw=None, commit=COMMIT, clean=True, slot=True, version=None):
    """A fresh build-system.sh --work: image/dist, kernel/dist, ab-slot, then dist (real
    package-system, carrying the slot under image/)."""
    raw = ext4_image() if raw is None else raw
    parts = Path(str(work) + '-parts')
    parts.mkdir(parents=True)
    kernel, image = TSB.SystemContracts.fixture(None, parts)
    (image / 'mirror-rootfs.img').write_bytes(raw)
    (image / 'rootfs-layout.json').write_text(json.dumps(ROOTFS.inspect(image / 'mirror-rootfs.img'),
                                                         sort_keys=True, indent=2) + '\n')
    (image / 'mirror-rootfs.img').unlink()
    (image / 'mirror-rootfs.img.xz').write_bytes(lzma.compress(raw, format=lzma.FORMAT_XZ))
    for name in ('ui-component.json',):
        (image / name).write_text(json.dumps({'version': 'fixture'}))
    components = json.loads((image / 'build-components.json').read_text())
    components.update(image_flavor=flavor, source={'commit': commit, 'tree_clean': clean})
    (image / 'build-components.json').write_text(json.dumps(components))
    refresh_artifacts(image)
    work.mkdir(parents=True)
    (work / 'kernel').mkdir()
    (work / 'image').mkdir()
    shutil.move(kernel, work / 'kernel/dist')
    shutil.move(image, work / 'image/dist')
    if slot:
        TRS.kernel_fixture(work / 'ab-kernel/dist')

        def run(rootfs, rootfs_sha256, kernel_dist, tag, out, slot_version):
            TRS.write_slot(Path(out), tag, TRS.KVER, rootfs_sha256, commit, slot_version)
        with mock.patch.object(TRS.R, 'check_kernel'), mock.patch.object(TRS.R, 'check_control_pins'), \
                mock.patch.object(TRS.R, 'run_build_slot', side_effect=run):
            TRS.R.build(work / 'image/dist', work / 'ab-kernel/dist', TAG, work / 'ab-slot',
                        work / 'ab-slot-build.json', expect_commit=commit, version=version)
    repackage(work, slot)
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

    def test_slot_set_is_inside_the_archive_and_pinned_by_its_release_manifest(self):
        result = self.make()
        d = json.loads((self.out / 'candidate-descriptor.json').read_text())
        archive = self.out / d['github']['asset']
        with tarfile.open(archive) as tar:
            raw_manifest = tar.extractfile('release-manifest.json').read()
            members = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        self.assertEqual(hashlib.sha256(raw_manifest).hexdigest(), d['release_manifest_sha256'])
        listed = json.loads(raw_manifest)['files']
        slot_members = ['image/ab-slot/' + n for n in ('slot.json', *MC.SLOT_FILES)] + ['image/ab-slot-build.json']
        for name in slot_members:
            with self.subTest(member=name):
                self.assertEqual(listed[name], hashlib.sha256(members[name]).hexdigest())
        self.assertEqual(members['image/ab-slot-build.json'], (self.work / 'ab-slot-build.json').read_bytes())
        # The flat ab-slot/ copies are the archived bytes; the build-tree receipt is not re-shipped.
        self.assertEqual(sorted(p.name for p in self.out.iterdir()),
                         sorted(['ab-slot', 'ab-slot-descriptor.json', 'candidate-descriptor.json',
                                 d['github']['asset'], d['github']['asset'][:-4] + '.release.json']))
        for name in ('slot.json', *MC.SLOT_FILES):
            self.assertEqual((self.out / 'ab-slot' / name).read_bytes(), members['image/ab-slot/' + name])
        ab = json.loads((self.out / 'ab-slot-descriptor.json').read_text())
        self.assertEqual((ab['kind'], ab['layout'], ab['hardware_qualified']), ('lumenos-ab-slot-candidate', 'ab-1', False))
        self.assertIn('not a pin', ab['authority'])
        self.assertEqual(ab['layout_admitted'], list(MC.LAYOUT_ADMITTED))
        self.assertIn('hardware_qualified false', ab['scope'])
        self.assertEqual(set(ab['archive_members']), set(slot_members))
        for name, row in ab['archive_members'].items():
            self.assertEqual(row, {'bytes': len(members[name]), 'sha256': listed[name]})
        self.assertEqual(ab['candidate'], {'repository': 'ril3y/lumenos', 'tag': TAG, 'asset': d['github']['asset'],
                                           'archive_sha256': d['archive']['sha256'],
                                           'release_manifest_sha256': d['release_manifest_sha256'],
                                           'rootfs_sha256': d['rootfs']['sha256'], 'source_commit': COMMIT})
        self.assertEqual(ab['slot']['source_rootfs_sha256'], d['rootfs']['sha256'])
        self.assertTrue(ab['slot']['kernel_release'].endswith('-ab1'))
        self.assertEqual(ab['receipt']['name'], 'image/ab-slot-build.json')
        self.assertEqual(result['ab_slot_descriptor_sha256'],
                         hashlib.sha256((self.out / 'ab-slot-descriptor.json').read_bytes()).hexdigest())

    def test_any_swapped_archived_slot_or_receipt_byte_is_refused(self):
        """A dist/ whose image/ab-slot* differs from the checked slot, even with a regenerated
        self-consistent release-manifest the exporter accepts, never becomes a candidate."""
        for name in ['ab-slot/' + n for n in ('slot.json', *MC.SLOT_FILES)] + ['ab-slot-build.json']:
            with self.subTest(member=name):
                bundle = self.work / 'dist'
                path = bundle / 'image' / name
                original = path.read_bytes()
                path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                manifest_path = bundle / 'release-manifest.json'
                manifest_raw = manifest_path.read_bytes()
                manifest = json.loads(manifest_raw)
                manifest['files']['image/' + name] = PKG.digest(path)
                manifest_path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + '\n')
                with self.assertRaisesRegex(ValueError, r'mixed or stale bundle.*' + re.escape(name)):
                    self.make()
                self.assertFalse(self.out.exists())
                path.write_bytes(original)
                manifest_path.write_bytes(manifest_raw)
        # And a bundle without the slot (or a candidate without one from a bundle with it).
        repackage(self.work, slot=False)
        with self.assertRaisesRegex(ValueError, r'mixed or stale bundle.*ab-slot'):
            self.make()
        repackage(self.work)
        with self.assertRaisesRegex(ValueError, r'mixed or stale bundle.*ab-slot'):
            self.make(with_slot=False, tag=TAG)
        self.make()

    def test_archived_slot_byte_swap_breaks_the_installer_pins(self):
        """What an installer checks: archive sha256, then each member against release-manifest."""
        self.make()
        d = json.loads((self.out / 'candidate-descriptor.json').read_text())
        data = (self.out / d['github']['asset']).read_bytes()
        with tarfile.open(self.out / d['github']['asset']) as tar:
            offsets = {m.name: (m.offset_data, m.size) for m in tar.getmembers()}
            listed = json.loads(tar.extractfile('release-manifest.json').read())['files']
        for name in ['image/ab-slot/' + n for n in ('slot.json', *MC.SLOT_FILES)] + ['image/ab-slot-build.json']:
            with self.subTest(member=name):
                start, size = offsets[name]
                swapped = bytearray(data)
                swapped[start + size - 1] ^= 1
                self.assertNotEqual(hashlib.sha256(swapped).hexdigest(), d['archive']['sha256'])
                self.assertNotEqual(hashlib.sha256(swapped[start:start + size]).hexdigest(), listed[name])

    def test_mixed_tree_refused_after_the_real_exporter_accepts_it(self):
        # dist/ is a self-consistent DEBUG bundle B; image/dist holds release receipts A.
        other = build_work(self.tmp / 'debug', flavor='debug', raw=ext4_image(5, fill=b'debug root '), slot=False)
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

    def reissue(self, change):
        """Apply CHANGE(bundle) to dist/, then rewrite release-manifest.json (and closure.json when
        CHANGE leaves a closure) so the bundle is self-consistent: only source binding can catch it."""
        bundle = self.work / 'dist'
        change(bundle)
        closure = bundle / 'tools/ab-1/closure.json'
        if closure.exists():
            doc = json.loads(closure.read_text())
            doc['files'] = {n: PKG.digest(bundle / 'tools/ab-1' / n) for n in doc['files']
                            if (bundle / 'tools/ab-1' / n).is_file()}
            closure.write_text(json.dumps(doc, sort_keys=True, indent=2) + '\n')
        manifest = json.loads((bundle / 'release-manifest.json').read_text())
        manifest['files'] = {str(p.relative_to(bundle)): PKG.digest(p) for p in sorted(bundle.rglob('*'))
                             if p.is_file() and p.name not in ('release-manifest.json', 'SHA256SUMS')}
        (bundle / 'release-manifest.json').write_text(json.dumps(manifest, sort_keys=True, indent=2) + '\n')

    def test_the_ab1_host_tools_must_be_the_reviewed_closure(self):
        tools = 'tools/ab-1/'
        cases = {
            'changed': lambda b: (b / tools / 'image/ab/prepare-userdata.py').write_text('# not reviewed\n'),
            'changed-profile': lambda b: (b / tools / 'image/ab/mke2fs.conf').write_text('[defaults]\n'),
            'missing-member': lambda b: (b / tools / 'services/lumenos-ab/lumenos-abctl').unlink(),
            'extra-member': lambda b: (b / tools / 'image/ab/helper.py').write_text('import os\n'),
            'all-removed': lambda b: shutil.rmtree(b / tools),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.tearDown_work()
                self.reissue(change)
                with self.assertRaisesRegex(ValueError, 'reviewed ab-1 host-tool closure'):
                    self.make()
                self.assertFalse(self.out.exists())

    def tearDown_work(self):
        if self.work.exists():
            shutil.rmtree(self.work)
            shutil.rmtree(Path(str(self.work) + '-parts'), ignore_errors=True)
        self.work = build_work(self.tmp / 'work')

    def test_a_candidate_without_a_slot_carries_no_host_tools(self):
        self.work = build_work(self.tmp / 'bare', slot=False)
        self.reissue(lambda b: (b / 'tools/ab-1').mkdir(parents=True) or
                     (b / 'tools/ab-1/closure.json').write_text('{"files": {}}'))
        with self.assertRaisesRegex(ValueError, 'reviewed ab-1 host-tool closure'):
            self.make(with_slot=False, tag=TAG)

    def test_the_closure_source_must_be_the_named_commit(self):
        with mock.patch.object(MC, 'committed_blob', side_effect=lambda c, n: (
                b'older' if n == 'image/ab/prepare-userdata.py' else fixture_blob(c, n))):
            with self.assertRaisesRegex(ValueError, "prepare-userdata.py in this tree is not --source-commit"):
                self.make()
        self.assertFalse(self.out.exists())

    def test_the_real_commit_lookup_reads_the_git_object_store(self):
        head = subprocess.run(['git', '-C', str(REPO), 'rev-parse', 'HEAD'], capture_output=True, text=True)
        if head.returncode != 0:
            self.skipTest('not a git checkout')
        shown = subprocess.run(['git', '-C', str(REPO), 'show', 'HEAD:image/ab/mke2fs.conf'], capture_output=True)
        self.assertEqual(REAL_COMMITTED_BLOB(head.stdout.strip(), 'image/ab/mke2fs.conf'), shown.stdout)
        self.assertIsNone(REAL_COMMITTED_BLOB('0' * 40, 'image/ab/mke2fs.conf'))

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
        with tarfile.open(next(self.out.glob('*.tar'))) as tar:
            self.assertFalse([n for n in tar.getnames() if 'ab-slot' in n])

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

    def rewrite_layout(self, work=None, base=None, **changes):
        """Codex's repro: edit rootfs-layout.json, re-record its artifact entry and regenerate the
        bundle, so source and bundle agree with each other and only the length claim is wrong."""
        work = work or self.work
        image = work / 'image/dist'
        layout = dict(base) if base is not None else json.loads((image / 'rootfs-layout.json').read_text())
        layout.update(changes)
        for key in [k for k, v in changes.items() if v is None]:
            del layout[key]
        (image / 'rootfs-layout.json').write_text(json.dumps(layout, sort_keys=True, indent=2) + '\n')
        refresh_artifacts(image)
        repackage(work, slot=False)
        return layout

    def test_aligned_length_mismatch_with_a_self_consistent_bundle_is_refused(self):
        bare = build_work(self.tmp / 'bare', slot=False)
        actual = json.loads((bare / 'image/dist/rootfs-layout.json').read_text())['bytes']
        self.assertEqual(actual, 4 * 4096)
        self.rewrite_layout(bare, bytes=actual + 4096)
        # package-system and package-download accept it: the bundle is self-consistent.
        probe = self.tmp / 'probe'
        probe.mkdir()
        ok = subprocess.run([sys.executable, '-I', str(REPO / 'scripts/package-download.py'), '--bundle',
                             str(bare / 'dist'), '--archive', str(probe / 'b.tar'), '--repository',
                             'ril3y/lumenos', '--tag', TAG], capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        with self.assertRaisesRegex(ValueError, 'expands to 16384 bytes; rootfs-layout.json declares 20480'):
            self.make(work=bare, with_slot=False, tag=TAG)
        self.assertFalse(self.out.exists())
        self.rewrite_layout(bare, bytes=actual - 4096)
        with self.assertRaisesRegex(ValueError, 'expands past the 12288 bytes'):
            self.make(work=bare, with_slot=False, tag=TAG)
        self.rewrite_layout(bare, bytes=actual)
        self.make(work=bare, with_slot=False, tag=TAG)

    def test_rootfs_layout_schema_geometry_and_bounds(self):
        bare = build_work(self.tmp / 'bare', slot=False)
        good = json.loads((bare / 'image/dist/rootfs-layout.json').read_text())
        cases = [({'filesystem': 'xfs'}, 'schema-1 ext4'), ({'schema': 2}, 'schema-1 ext4'),
                 ({'schema': True}, 'schema-1 ext4'), ({'block_bytes': 3000}, 'not an ext4 block size'),
                 ({'block_bytes': True}, 'not an ext4 block size'),
                 ({'bytes': good['bytes'] + 100}, 'whole number of 4096-byte blocks'),
                 ({'bytes': True, 'block_bytes': 1024}, 'whole number'), ({'bytes': 0}, 'whole number'),
                 ({'bytes': float(good['bytes'])}, 'whole number'),
                 ({'bytes': MC.MAX_ROOT_BYTES + 4096}, 'whole number'),
                 ({'sha256': good['sha256'] + '\n'}, 'sha256 is malformed'),
                 ({'sha256': good['sha256'].upper()}, 'sha256 is malformed'),
                 ({'block_bytes': None}, 'must have exactly'), ({'extra': 1}, 'must have exactly'),
                 ({'scope': 5}, 'scope is malformed'),
                 # Whole 1 KiB blocks of the right length, but the superblock says 4 KiB blocks.
                 ({'block_bytes': 1024}, 'ext4 geometry')]
        for changes, message in cases:
            with self.subTest(changes=changes):
                self.rewrite_layout(bare, base=good, **changes)
                with self.assertRaisesRegex(ValueError, message):
                    self.make(work=bare, with_slot=False, tag=TAG)
                self.assertFalse(self.out.exists())

    def test_superblock_must_describe_the_expanded_length(self):
        # The superblock claims 5 blocks but the image is 4 blocks long; layout matches the bytes.
        raw = bytearray(ext4_image())
        struct.pack_into('<I', raw, 1024 + 4, 5)
        bare = build_work(self.tmp / 'bare', slot=False, raw=ext4_image())
        image = bare / 'image/dist'
        (image / 'mirror-rootfs.img.xz').write_bytes(lzma.compress(bytes(raw), format=lzma.FORMAT_XZ))
        self.rewrite_layout(bare, sha256=hashlib.sha256(raw).hexdigest())
        with self.assertRaisesRegex(ValueError, 'ext4 geometry'):
            self.make(work=bare, with_slot=False, tag=TAG)
        (image / 'mirror-rootfs.img.xz').write_bytes(b'not xz')
        self.rewrite_layout(bare)
        with self.assertRaisesRegex(ValueError, 'does not decompress'):
            self.make(work=bare, with_slot=False, tag=TAG)

    def test_package_system_carries_only_a_well_formed_slot(self):
        args = (self.work / 'kernel/dist', self.work / 'image/dist', self.tmp / 'dist2')
        slot, receipt = self.work / 'ab-slot', self.work / 'ab-slot-build.json'
        with self.assertRaisesRegex(ValueError, 'go together'):
            PKG.package(*args, slot, None)
        (slot / 'extra').write_text('x')
        with self.assertRaisesRegex(ValueError, 'exactly slot.json'):
            PKG.package(*args, slot, receipt)
        (slot / 'extra').unlink()
        original = (slot / 'initrd').read_bytes()
        (slot / 'initrd').write_bytes(original + b'!')
        with self.assertRaisesRegex(ValueError, 'initrd does not match slot.json'):
            PKG.package(*args, slot, receipt)
        (slot / 'initrd').write_bytes(original)
        data = json.loads(receipt.read_text())
        receipt.write_text(json.dumps({**data, 'rootfs': {**data['rootfs'], 'sha256': '0' * 64}}))
        with self.assertRaisesRegex(ValueError, 'does not name this slot.json and rootfs'):
            PKG.package(*args, slot, receipt)
        self.assertFalse((self.tmp / 'dist2').exists())

    def test_command_line(self):
        self.out.mkdir()
        self.assertEqual(MC.main(['--build', str(self.work), '--out', str(self.out), '--source-commit', COMMIT]), 1)
        self.out.rmdir()
        self.assertEqual(MC.main(['--build', str(self.work), '--out', str(self.out), '--source-commit', COMMIT]), 0)
        self.assertTrue((self.out / 'ab-slot-descriptor.json').is_file())


if __name__ == '__main__':
    unittest.main()
