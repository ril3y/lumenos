import hashlib
import importlib.util
import json
import lzma
from pathlib import Path
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('make_candidate', REPO / 'image/make-candidate.py')
MC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MC)


class MakeCandidate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.build = Path(self.tmp.name) / 'work'
        self.image = self.build / 'image' / 'dist'
        self.image.mkdir(parents=True)
        (self.build / 'dist').mkdir()
        raw = b'rootfs-bytes' * 100
        (self.image / 'mirror-rootfs.img.xz').write_bytes(lzma.compress(raw, format=lzma.FORMAT_XZ))
        (self.image / 'mirror-boot.img').write_bytes(b'boot')
        for name in MC.RECEIPTS:
            (self.image / name).write_text('{}\n')
        (self.image / 'build-components.json').write_text(json.dumps({'image_flavor': 'release', 'kernel_release': 'k1'}))
        (self.image / 'rootfs-layout.json').write_text(json.dumps({'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}))
        self.out = Path(self.tmp.name) / 'out'

    def fake_package(self, argv, check):
        archive = Path(argv[argv.index('--archive') + 1])
        tag = argv[argv.index('--tag') + 1]
        archive.write_bytes(b'archive')
        (archive.parent / ('lumenos-mirror-%s.release.json' % tag)).write_text(json.dumps({
            'repository': 'ril3y/lumenos', 'tag': tag, 'asset': archive.name, 'bytes': 7,
            'sha256': hashlib.sha256(b'archive').hexdigest(), 'release_manifest_sha256': 'm' * 64}))

    def make(self):
        with mock.patch.object(MC.subprocess, 'run', side_effect=self.fake_package):
            return MC.make(self.build, self.out, 'lumenos-candidate-x', 'ril3y/lumenos', 'a' * 40)

    def test_fresh_shape_null_parent_and_exact_base5(self):
        d = self.make()
        self.assertIsNone(d['parent_rootfs_sha256'])
        self.assertEqual(set(d['receipts']), set(MC.RECEIPTS))
        self.assertNotIn('offline-rootfs-derivation.json', d['receipts'])
        self.assertEqual((d['github']['published'], d['hardware_qualified'], d['kernel_release']), (False, False, 'k1'))
        self.assertEqual(json.loads((self.out / 'candidate-descriptor.json').read_text()), d)

    def test_refusals(self):
        (self.image / 'offline-rootfs-derivation.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'derived build'):
            self.make()
        (self.image / 'offline-rootfs-derivation.json').unlink()
        (self.image / 'build-components.json').write_text(json.dumps({'image_flavor': 'debug', 'kernel_release': 'k'}))
        with self.assertRaisesRegex(ValueError, 'release-flavor'):
            self.make()
        (self.image / 'build-components.json').write_text(json.dumps({'image_flavor': 'release', 'kernel_release': 'k'}))
        (self.image / 'rootfs-layout.json').write_text(json.dumps({'sha256': '0' * 64, 'bytes': 1}))
        with self.assertRaisesRegex(ValueError, 'does not expand'):
            self.make()

    def test_output_must_be_fresh_and_commit_exact(self):
        self.out.mkdir()
        with self.assertRaisesRegex(ValueError, 'fresh'):
            self.make()
        self.assertEqual(MC.main(['--build', str(self.build), '--out', str(self.out) + '2', '--tag', 't',
                                  '--source-commit', 'abc']), 1)


if __name__ == '__main__':
    unittest.main()
