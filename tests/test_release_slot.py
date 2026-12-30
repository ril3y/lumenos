"""image/ab/build-release-slot.py: the slot comes from the image's own rootfs and an ab1 kernel."""
import hashlib
import importlib.util
import json
from pathlib import Path
import lzma
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_slot', ROOT / 'image/ab/build-release-slot.py')
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)
COMMIT = '0123456789abcdef0123456789abcdef01234567'
KVER = '6.18.60-lumenos-cma256-ab1'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_slot(out, slot_tag, kver, rootfs_sha256, commit, version=None, **override):
    """What image/ab/build-slot.py leaves in OUT (contents are fixtures)."""
    out.mkdir()
    files = {}
    for name in R.SLOT_FILES:
        data = ('slot %s\n' % name).encode()
        (out / name).write_bytes(data)
        files[name] = {'bytes': len(data), 'sha256': digest(data)}
    slot = {'schema': 1, 'layout': 'ab-1', 'tag': slot_tag, 'kernel_release': kver,
            'source_rootfs_sha256': rootfs_sha256, 'files': files, 'root_paths': 3, 'xattrs': {},
            'source_commit': commit, **({'version': version} if version else {}), **override}
    (out / 'slot.json').write_text(json.dumps(slot, indent=2, sort_keys=True) + '\n')


def image_fixture(image, flavor='release', commit=COMMIT, raw=b'root image bytes'):
    image.mkdir(parents=True)
    (image / 'mirror-rootfs.img.xz').write_bytes(b'xz:' + raw)
    (image / 'rootfs-layout.json').write_text(json.dumps({'schema': 1, 'bytes': len(raw), 'sha256': digest(raw)}))
    (image / 'build-components.json').write_text(json.dumps({
        'image_flavor': flavor, 'kernel_release': '6.18.60-lumenos-cma256',
        'source': {'commit': commit, 'tree_clean': True}}))
    return digest(raw)


def kernel_fixture(kernel, kver=KVER):
    kernel.mkdir(parents=True)
    for name in ('Image', 'imx8mm-mirror.dtb'):
        (kernel / name).write_bytes(name.encode())
    (kernel / 'kernelrelease').write_text(kver + '\n')
    (kernel / 'kernel-build.json').write_text(json.dumps({
        'state': 'compiled-and-offline-checked', 'profile': 'mirror-cma256-ab1', 'kernelrelease': kver,
        'artifacts': {n: digest(n.encode()) for n in ('Image', 'imx8mm-mirror.dtb')}}))


class ReleaseSlot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.image, self.kernel = self.work / 'image/dist', self.work / 'ab-kernel/dist'
        self.rootfs_sha = image_fixture(self.image)
        kernel_fixture(self.kernel)
        self.calls = []

    def fake_build_slot(self, **override):
        def run(rootfs, rootfs_sha256, kernel_dist, tag, out, version):
            self.calls.append((Path(rootfs).name, rootfs_sha256, Path(kernel_dist), tag))
            write_slot(Path(out), tag, KVER, rootfs_sha256, COMMIT, version, **override)
        return run

    def build(self, run=None, **kw):
        with mock.patch.object(R, 'check_kernel') as check, mock.patch.object(R, 'check_control_pins'), \
                mock.patch.object(R, 'run_build_slot', side_effect=run or self.fake_build_slot()):
            result = R.build(self.image, self.kernel, kw.pop('tag', 'lumenos-test'), self.work / 'ab-slot',
                             self.work / 'ab-slot-build.json', **kw)
            check.assert_called_once_with(self.kernel, 'mirror-cma256-ab1')
            return result

    def test_receipt_binds_image_rootfs_ab1_kernel_and_slot_files(self):
        data = self.build(expect_commit=COMMIT)
        self.assertEqual(self.calls, [('mirror-rootfs.img.xz', self.rootfs_sha, self.kernel, 'lumenos-test')])
        self.assertEqual((data['kind'], data['layout'], data['tag'], data['image_flavor'], data['source_commit']),
                         ('lumenos-ab-slot-build', 'ab-1', 'lumenos-test', 'release', COMMIT))
        self.assertEqual(data['rootfs']['sha256'], self.rootfs_sha)
        self.assertEqual(data['kernel']['kernel_release'], KVER)
        raw = (self.work / 'ab-slot/slot.json').read_bytes()
        self.assertEqual(data['slot_json'], {'bytes': len(raw), 'sha256': digest(raw)})
        self.assertEqual(sorted(data['files']), sorted(R.SLOT_FILES))
        self.assertEqual(json.loads((self.work / 'ab-slot-build.json').read_text()), data)

    def test_the_slot_records_its_os_version(self):
        captured = []
        fake = self.fake_build_slot()

        def run(rootfs, rootfs_sha256, kernel_dist, tag, out, version):
            captured.append(version)
            fake(rootfs, rootfs_sha256, kernel_dist, tag, out, version)
        data = self.build(run=run, expect_commit=COMMIT)
        dev = '0.0.0-dev.' + COMMIT[:12]                     # default: below every release
        self.assertEqual((captured, data['version']), ([dev], dev))
        self.assertEqual(json.loads((self.work / 'ab-slot/slot.json').read_text())['version'], dev)
        shutil.rmtree(self.work / 'ab-slot'); (self.work / 'ab-slot-build.json').unlink()
        self.assertEqual(self.build(expect_commit=COMMIT, version='1.4.0')['version'], '1.4.0')

    def test_a_bad_or_unrecorded_version_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'MAJOR.MINOR.PATCH'):
            self.build(version='latest')
        self.assertFalse((self.work / 'ab-slot').exists())   # refused before building

        def ignores(rootfs, rootfs_sha256, kernel_dist, tag, out, version):
            write_slot(Path(out), tag, KVER, rootfs_sha256, COMMIT, '9.9.9')
        with self.assertRaisesRegex(ValueError, "version '9.9.9' is not 1.4.0"):
            self.build(run=ignores, version='1.4.0')
        self.assertFalse((self.work / 'ab-slot-build.json').exists())

    def test_refuses_non_ab1_kernel_before_building(self):
        kernel_fixture(self.work / 'plain', '6.18.60-lumenos-cma256')
        self.kernel = self.work / 'plain'
        with self.assertRaisesRegex(ValueError, 'not an ab1-profile'):
            self.build()
        self.assertEqual(self.calls, [])

    def test_refuses_changed_kernel_artifact_and_unrecorded_or_other_commit(self):
        (self.kernel / 'Image').write_bytes(b'other kernel')
        with self.assertRaisesRegex(ValueError, 'kernel artifact mismatch'):
            self.build()
        kernel_fixture(self.work / 'k2')
        self.kernel = self.work / 'k2'
        with self.assertRaisesRegex(ValueError, 'not ' + 'f' * 40):
            self.build(expect_commit='f' * 40)
        components = json.loads((self.image / 'build-components.json').read_text())
        components.pop('source')
        (self.image / 'build-components.json').write_text(json.dumps(components))
        with self.assertRaisesRegex(ValueError, 'no source commit'):
            self.build()
        self.assertEqual(self.calls, [])

    def test_refuses_slot_that_does_not_bind_to_this_build(self):
        cases = {'rootfs': ({'source_rootfs_sha256': '0' * 64}, 'not built from this image rootfs'),
                 'kernel': ({'kernel_release': '6.18.60-lumenos-cma256'}, 'not the ab1 kernel'),
                 'commit': ({'source_commit': 'e' * 40}, 'built from commit'),
                 'tag': ({'tag': 'other'}, 'for tag'),
                 'files': ({'files': {}}, 'exactly')}
        for name, (override, message) in cases.items():
            with self.subTest(name=name):
                for path in (self.work / 'ab-slot', self.work / 'ab-slot-build.json'):
                    if path.is_dir():
                        [p.unlink() for p in path.iterdir()]
                        path.rmdir()
                with self.assertRaisesRegex(ValueError, message):
                    self.build(run=self.fake_build_slot(**override))
                self.assertFalse((self.work / 'ab-slot-build.json').exists())

    def test_refuses_slot_file_changed_after_slot_json(self):
        def run(rootfs, rootfs_sha256, kernel_dist, tag, out, version):
            write_slot(Path(out), tag, KVER, rootfs_sha256, COMMIT, version)
            (Path(out) / 'root.img').write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'root.img does not match'):
            self.build(run=run)

    def test_control_backend_os_pins_must_match_the_slot_root(self):
        pin = lambda data: {'bytes': len(data), 'sha256': digest(data)}
        files = {'usr/local/sbin/lumenos-os-update': b'updater', 'usr/local/sbin/lumenos-abctl': b'abctl','usr/local/lib/lumenos-update/os_delta.py':b'delta'}
        backend = {'os': {'updater': pin(b'updater'), 'abctl': pin(b'abctl'),'delta':pin(b'delta')}}
        def root(**changes):
            tree = {**files, R.SLOT.CONTROL_BACKEND: json.dumps(backend).encode(), **changes}
            return lambda image, rel: tree.get(rel)
        with mock.patch.object(R, 'slot_root_file', side_effect=root()):
            R.check_control_pins('root.img')
        for name, change, message in (
                ('updater', {'usr/local/sbin/lumenos-os-update': b'other'}, 'lumenos-os-update'),
                ('abctl', {'usr/local/sbin/lumenos-abctl': None}, 'lumenos-abctl'),
                ('unpinned', {R.SLOT.CONTROL_BACKEND: b'{}'}, 'os pins'),
                ('no backend', {R.SLOT.CONTROL_BACKEND: None}, 'no control backend')):
            with self.subTest(name=name), mock.patch.object(R, 'slot_root_file', side_effect=root(**change)):
                with self.assertRaisesRegex(ValueError, message):
                    R.check_control_pins('root.img')

    def test_debug_flavor_is_recorded_not_hidden(self):
        image_fixture(self.work / 'debug-image', flavor='debug')
        self.image = self.work / 'debug-image'
        self.assertEqual(self.build()['image_flavor'], 'debug')

    def test_outputs_must_be_new_and_tag_fixed(self):
        (self.work / 'ab-slot').mkdir()
        with self.assertRaisesRegex(ValueError, 'must be new'):
            self.build()
        (self.work / 'ab-slot').rmdir()
        for tag in ('latest', '', '-x', 'a/b'):
            with self.assertRaisesRegex(ValueError, 'fixed release tag'):
                self.build(tag=tag)

    def test_build_system_runs_slot_after_image_with_the_ab1_profile(self):
        text = (ROOT / 'scripts/build-system.sh').read_text()
        self.assertIn('AB_PROFILE=mirror-cma256-ab1', text)
        profiles = json.loads((ROOT / 'kernel/config/profiles.json').read_text())['profiles']
        self.assertTrue(profiles['mirror-cma256-ab1']['localversion'].endswith(R.AB_SUFFIX))
        self.assertIn('image/ab/build-release-slot.py --image-dist "$WORK/image/dist"', text)
        body = text.split('python3 -I scripts/package-system.py', 1)[1]
        self.assertIn('\nbuild_slot\n', body)
        self.assertIn('image|kernel|slot|reproducibility|checks', text)
        recipe = (ROOT / 'build/containers/system.Containerfile').read_text()
        for package in ('fakeroot', 'squashfs-tools', 'e2fsprogs'):
            self.assertIn(' ' + package, recipe)


TOOLS = ('fakeroot', 'mksquashfs', 'unsquashfs', 'aarch64-linux-gnu-gcc', 'xz')


@unittest.skipUnless(all(shutil.which(t) for t in TOOLS) and Path('/usr/sbin/mkfs.ext4').exists()
                     and Path('/usr/sbin/debugfs').exists(), 'needs fakeroot, squashfs-tools, e2fsprogs, cross gcc')
class RealBuildSlot(unittest.TestCase):
    """The real build-slot.py on a small ext4 delivered as mirror-rootfs.img.xz."""
    def test_release_slot_from_compressed_image_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = work / 'src'
            for d in ('usr/lib/modules/6.18.60-old', 'usr/local/sbin', 'usr/local/lib/mirror-reboot',
                      'usr/share/lumenos', 'etc'):
                (src / d).mkdir(parents=True)
            (src / 'lib').symlink_to('usr/lib')
            (src / 'usr/local/sbin/mirror-buttond').write_bytes(b'old')
            (src / 'usr/local/lib/mirror-reboot/mirror_reset_now.ko').write_bytes(b'old')
            (src / 'etc/fstab').write_text('LABEL=MIRRORROOT / ext4 defaults 0 1\n')
            backend = src / R.SLOT.CONTROL_BACKEND
            backend.parent.mkdir(parents=True)
            pin = lambda rel: {'bytes': len((ROOT / rel).read_bytes()),
                               'sha256': digest((ROOT / rel).read_bytes())}
            pins = {'os': {'updater': pin('services/lumenos-ab/lumenos-os-update'),
                           'abctl': pin('services/lumenos-ab/lumenos-abctl'),'delta':pin('services/lumenos-update/os_delta.py')}}
            backend.write_text(json.dumps(pins))
            ext4 = work / 'rootfs.img'
            with open(ext4, 'wb') as f:
                f.truncate(32 << 20)
            subprocess.run(['/usr/sbin/mkfs.ext4', '-q', '-F', '-d', str(src), str(ext4)], check=True)
            raw = ext4.read_bytes()
            commit = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
            image = work / 'image/dist'
            image_fixture(image, commit=commit, raw=raw)
            (image / 'mirror-rootfs.img.xz').write_bytes(lzma.compress(raw, format=lzma.FORMAT_XZ))
            kernel = work / 'ab-kernel/dist'
            kernel_fixture(kernel)
            (kernel / 'modules/lib/modules' / KVER / 'extra').mkdir(parents=True)
            (kernel / 'modules/lib/modules' / KVER / 'extra/mirror_reset_now.ko').write_bytes(b'new-reboot')
            (kernel / 'mirror-buttond').write_bytes(b'new-buttond')
            with mock.patch.object(R, 'check_kernel'):
                data = R.build(image, kernel, 'lumenos-test', work / 'ab-slot', work / 'ab-slot-build.json',
                               expect_commit=commit)
            self.assertEqual(data['rootfs']['sha256'], digest(raw))
            slot = json.loads((work / 'ab-slot/slot.json').read_text())
            self.assertEqual((slot['source_rootfs_sha256'], slot['kernel_release'], slot['tag']),
                             (digest(raw), KVER, 'lumenos-test'))
            self.assertEqual(sorted(os.listdir(work / 'ab-slot')), sorted(R.SLOT_FILES + ('slot.json',)))
            # A stale pin in the image's control backend stops build-slot.py itself.
            pins['os']['abctl']['sha256'] = '0' * 64
            backend.write_text(json.dumps(pins))
            stale = work / 'stale.img'
            with open(stale, 'wb') as f:
                f.truncate(32 << 20)
            subprocess.run(['/usr/sbin/mkfs.ext4', '-q', '-F', '-d', str(src), str(stale)], check=True)
            proc = subprocess.run(['python3', '-I', str(R.BUILD_SLOT), '--rootfs', str(stale), '--rootfs-sha256',
                                   digest(stale.read_bytes()), '--kernel-dist', str(kernel), '--tag', 't',
                                   '--out', str(work / 'stale-slot')], capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn('control backend os pins', proc.stdout + proc.stderr)


if __name__ == '__main__':
    unittest.main()
