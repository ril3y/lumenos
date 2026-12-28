"""image/make-release-statement.py: binds a candidate exactly, refuses any disagreement, and the
statement verifies with ssh-keygen in its own namespace (docs/release-trust.md)."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_statement', ROOT / 'image/make-release-statement.py')
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)
COMMIT = '0123456789abcdef0123456789abcdef01234567'
TAG = 'lumenos-os-9.1.2'
ASSET = 'lumenos-mirror-%s.tar' % TAG


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_candidate(root, **change):
    """A small candidate in make-candidate.py's shape; keyword args perturb one thing."""
    slot_bytes = {name: ('%s payload' % name).encode() for name in S.SLOT_FILES}
    slot = {'schema': 1, 'layout': 'ab-1', 'version': change.get('slot_version', '9.1.2'),
            'tag': change.get('slot_tag', TAG), 'source_commit': COMMIT,
            'kernel_release': '6.18.60-lumenos-cma256-ab1',
            'files': {n: {'bytes': len(b), 'sha256': sha(b)} for n, b in slot_bytes.items()}}
    slot_raw = json.dumps(slot, sort_keys=True).encode()
    members = {'image/ab-slot-build.json': b'{"receipt": 1}',
               'image/ab-slot/slot.json': slot_raw,
               'tools/ab-1/closure.json': b'{"tools": 1}'}
    members.update({'image/ab-slot/' + n: b for n, b in slot_bytes.items()})
    files = {name: sha(data) for name, data in members.items()}
    if 'manifest_lie' in change:
        files[change['manifest_lie']] = '0' * 64
    manifest = json.dumps({'schema': 1, 'files': files}, sort_keys=True).encode()
    members['release-manifest.json'] = manifest
    root.mkdir()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    archive = buf.getvalue()
    if change.get('archive_tamper'):
        archive = archive[:-1] + b'\x01'
    (root / ASSET).write_bytes(archive)
    desc = {'schema': 1, 'kind': 'lumenos-generic-image-candidate',
            'archive': {'bytes': len(archive), 'sha256': sha(buf.getvalue())},
            'release_manifest_sha256': sha(manifest), 'source_commit': COMMIT,
            'hardware_qualified': change.get('qualified', False),
            'github': {'repository': 'example/lumenos', 'tag': TAG, 'asset': ASSET, 'published': False}}
    (root / 'candidate-descriptor.json').write_text(json.dumps(desc, sort_keys=True))
    (root / 'ab-slot').mkdir()
    for name, data in slot_bytes.items():
        (root / 'ab-slot' / name).write_bytes(data + (b'x' if change.get('flat_tamper') == name else b''))
    (root / 'ab-slot' / 'slot.json').write_bytes(slot_raw)
    return desc, slot


class ReleaseStatement(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_statement_binds_every_value_from_the_candidate(self):
        desc, slot = make_candidate(self.tmp / 'c')
        st = S.build(self.tmp / 'c', '9.1.2')
        self.assertEqual((st['kind'], st['namespace'], st['schema']), (S.KIND, 'lumenos-release', 1))
        self.assertEqual((st['repository'], st['tag'], st['version'], st['asset']),
                         ('example/lumenos', TAG, '9.1.2', ASSET))
        self.assertEqual(st['archive'], desc['archive'])
        self.assertEqual(st['release_manifest_sha256'], desc['release_manifest_sha256'])
        self.assertEqual(st['candidate_descriptor'], desc)
        self.assertEqual(st['candidate_descriptor_sha256'],
                         sha((self.tmp / 'c' / 'candidate-descriptor.json').read_bytes()))
        self.assertEqual(st['ab1']['tool_protocol'], sha(b'{"tools": 1}'))
        self.assertEqual(st['ab1']['slot_build'], {'bytes': 14, 'sha256': sha(b'{"receipt": 1}')})
        self.assertEqual(st['ab1']['slot_files'], slot['files'])
        self.assertIs(st['hardware_qualified'], False)

    def test_every_disagreement_refuses(self):
        cases = {'archive_tamper': True, 'manifest_lie': 'image/ab-slot/root.img',
                 'flat_tamper': 'initrd', 'slot_tag': 'lumenos-os-9.1.1', 'slot_version': '9.1.1',
                 'qualified': True}
        for i, (key, value) in enumerate(cases.items()):
            with self.subTest(key):
                make_candidate(self.tmp / str(i), **{key: value})
                with self.assertRaises((S.Refused, ValueError)):
                    S.build(self.tmp / str(i), '9.1.2')
        make_candidate(self.tmp / 'v')
        for bad in ('9.1', 'v9.1.2', '09.1.2', ''):
            with self.subTest(version=bad), self.assertRaises(S.Refused):
                S.build(self.tmp / 'v', bad)

    def test_main_writes_once_and_never_overwrites(self):
        make_candidate(self.tmp / 'c')
        out = self.tmp / 'release-statement.json'
        self.assertEqual(S.main(['--candidate', str(self.tmp / 'c'), '--version', '9.1.2', '--out', str(out)]), 0)
        first = out.read_bytes()
        self.assertEqual(S.main(['--candidate', str(self.tmp / 'c'), '--version', '9.1.2', '--out', str(out)]), 1)
        self.assertEqual(out.read_bytes(), first)

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'ssh-keygen not installed')
    def test_signed_statement_verifies_only_in_its_namespace_and_for_trusted_keys(self):
        make_candidate(self.tmp / 'c')
        out = self.tmp / 'release-statement.json'
        S.main(['--candidate', str(self.tmp / 'c'), '--version', '9.1.2', '--out', str(out)])
        key = self.tmp / 'key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', key], check=True)
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', key, '-n', 'lumenos-release', out],
                       check=True, capture_output=True)
        pub = (self.tmp / 'key.pub').read_text().split()
        signers = self.tmp / 'allowed_signers'
        signers.write_text('fork-release namespaces="lumenos-release" %s %s\n' % (pub[0], pub[1]))

        def verify(namespace, data, allowed=signers):
            return subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', allowed, '-I', 'fork-release',
                                   '-n', namespace, '-s', str(out) + '.sig'],
                                  input=data, capture_output=True).returncode

        self.assertEqual(verify('lumenos-release', out.read_bytes()), 0)
        self.assertNotEqual(verify('lumenos-os-update', out.read_bytes()), 0)
        self.assertNotEqual(verify('lumenos-release', out.read_bytes().replace(b'9.1.2', b'9.1.3')), 0)
        stranger = self.tmp / 'stranger'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', stranger], check=True)
        spub = (self.tmp / 'stranger.pub').read_text().split()
        other = self.tmp / 'other'
        other.write_text('fork-release namespaces="lumenos-release" %s %s\n' % (spub[0], spub[1]))
        self.assertNotEqual(verify('lumenos-release', out.read_bytes(), other), 0)


if __name__ == '__main__':
    unittest.main()
