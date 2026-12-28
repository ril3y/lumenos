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
VERSION = '9.1.2'
ASSET = 'lumenos-mirror-%s.tar' % TAG
BASE_KERNEL = '6.18.60-lumenos-cma256'
KVER = BASE_KERNEL + '-ab1'
OTHER_XZ = {'bytes': 4096, 'sha256': hashlib.sha256(b'rootfs').hexdigest(), 'xz_bytes': 4,
            'xz_sha256': hashlib.sha256(b'evil').hexdigest()}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dig(data):
    return {'bytes': len(data), 'sha256': sha(data)}


def apply(d, over):
    for k, v in over.items():
        if v is None:
            d.pop(k, None)
        else:
            d[k] = v
    return d


def make_candidate(root, slot_over=(), receipt_over=(), desc_over=(), desc_raw=None,
                   member_edit=(), extra_members=(), dup_member=None, symlink=None,
                   sums_edit=None, flat_tamper=None, archive_tamper=False, manifest_lie=None):
    """A small candidate in make-candidate.py's real shape; each argument perturbs one thing."""
    slot_bytes = {name: ('%s payload' % name).encode() for name in S.SLOT_FILES}
    slot = apply({'schema': 1, 'layout': 'ab-1', 'version': VERSION, 'tag': TAG,
                  'source_commit': COMMIT, 'kernel_release': KVER,
                  'files': {n: dig(b) for n, b in slot_bytes.items()}}, dict(slot_over))
    slot_raw = S.canonical(slot)
    receipt_bytes = {name: ('{"%s": 1}' % name).encode() for name in S.DESCRIPTOR_RECEIPTS}
    xz, boot = b'compressed rootfs', b'generic boot image'
    rootfs = {'bytes': 4096, 'sha256': sha(b'rootfs'), 'xz_bytes': len(xz), 'xz_sha256': sha(xz)}
    receipt = apply({'schema': 1, 'kind': 'lumenos-ab-slot-build', 'layout': 'ab-1',
                     'hardware_qualified': False, 'image_flavor': 'release',
                     'source_commit': COMMIT, 'tag': TAG, 'version': VERSION,
                     'kernel': {'kernel_release': KVER, 'profile': 'mirror-cma256-ab1',
                                'kernel_build': dig(b'kb')},
                     'slot_json': dig(slot_raw), 'files': slot['files'], 'rootfs': rootfs,
                     'image_receipts': {n: dig(receipt_bytes[n])
                                        for n in ('build-components.json', 'rootfs-layout.json')}},
                    dict(receipt_over))
    members = {S.SLOT_DIR + n: b for n, b in slot_bytes.items()}
    members.update({S.SLOT_DIR + 'slot.json': slot_raw, S.RECEIPT: S.canonical(receipt),
                    S.CLOSURE: b'{"tools": 1}\n'})
    members.update({'image/' + n: b for n, b in receipt_bytes.items()})
    members.update({'image/mirror-rootfs.img.xz': xz, 'image/mirror-boot.img': boot})
    files = {name: sha(data) for name, data in members.items()}
    if manifest_lie:
        files[manifest_lie] = '0' * 64
    manifest = S.canonical({'schema': 1, 'files': files, 'hardware_qualified': False,
                            'per_unit_firmware_shipped': False, 'kernelrelease': BASE_KERNEL})
    members.update(dict(member_edit))           # after the manifest: the archive lies to it
    sums = ''.join('%s  %s\n' % (h, n) for n, h in sorted(files.items()))
    sums += '%s  release-manifest.json\n' % sha(manifest)
    if sums_edit:
        sums = sums_edit(sums)
    root.mkdir()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w', format=tarfile.PAX_FORMAT) as tar:
        def add(name, data):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, data in members.items():
            add(name, data)
        add('release-manifest.json', manifest)
        add('SHA256SUMS', sums.encode())
        for name, data in extra_members:
            add(name, data)
        if dup_member:
            add(dup_member, members[dup_member])
        if symlink:
            info = tarfile.TarInfo(symlink)
            info.type = tarfile.SYMTYPE
            info.linkname = '/etc/passwd'
            tar.addfile(info)
    archive = buf.getvalue()
    (root / ASSET).write_bytes(archive[:-1] + b'\x01' if archive_tamper else archive)
    desc = apply({'schema': 1, 'kind': 'lumenos-generic-image-candidate', 'archive': dig(archive),
                  'release_manifest_sha256': sha(manifest), 'source_commit': COMMIT,
                  'hardware_qualified': False, 'parent_rootfs_sha256': None,
                  'rootfs': rootfs, 'receipts': {n: dig(b) for n, b in receipt_bytes.items()},
                  'boot': dig(boot), 'kernel_release': BASE_KERNEL, 'scope': S.DESCRIPTOR_SCOPE,
                  'github': {'repository': 'example/lumenos', 'tag': TAG, 'asset': ASSET,
                             'published': False}}, dict(desc_over))
    raw = desc_raw(desc) if desc_raw else S.canonical(desc)
    (root / 'candidate-descriptor.json').write_bytes(raw)
    (root / 'ab-slot').mkdir()
    for name, data in slot_bytes.items():
        (root / 'ab-slot' / name).write_bytes(data + (b'x' if flat_tamper == name else b''))
    (root / 'ab-slot' / 'slot.json').write_bytes(slot_raw)
    return desc, slot, members


class ReleaseStatement(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.n = 0

    def cand(self, **kw):
        self.n += 1
        root = self.tmp / ('c%d' % self.n)
        return root, make_candidate(root, **kw)

    def test_statement_binds_every_value_from_the_candidate(self):
        root, (desc, slot, members) = self.cand()
        st = S.build(root, VERSION)
        self.assertEqual((st['kind'], st['namespace'], st['schema']), (S.KIND, 'lumenos-release', 1))
        self.assertEqual((st['repository'], st['tag'], st['version'], st['asset']),
                         ('example/lumenos', TAG, VERSION, ASSET))
        self.assertEqual(st['archive'], desc['archive'])
        self.assertEqual(st['release_manifest_sha256'], desc['release_manifest_sha256'])
        self.assertEqual(st['candidate_descriptor'], desc)
        raw = (root / 'candidate-descriptor.json').read_bytes()
        self.assertEqual(st['candidate_descriptor_sha256'], sha(raw))
        # A verifier reproduces the descriptor binding from the embedded object alone.
        self.assertEqual(sha(S.canonical(st['candidate_descriptor'])), st['candidate_descriptor_sha256'])
        self.assertEqual(st['ab1']['tool_protocol'], sha(members[S.CLOSURE]))
        self.assertEqual(st['ab1']['slot_build'], dig(members[S.RECEIPT]))
        self.assertEqual(st['ab1']['slot_json'], dig(members[S.SLOT_DIR + 'slot.json']))
        self.assertEqual(st['ab1']['slot_files'], slot['files'])
        self.assertEqual(st['kernel_release'], KVER)
        self.assertIs(st['hardware_qualified'], False)

    def test_every_disagreement_refuses(self):
        def duplicate_key(desc):
            return S.canonical(desc).replace(b'"schema": 1', b'"schema": 1,\n  "schema": 1', 1)

        def bad_sums(text):
            line = text.splitlines()[0]
            return text.replace(line, '0' * 64 + line[64:], 1)
        cases = {
            # code-lulu probe 1: a different archived root.img, manifest and flat copy unchanged
            'archived payload swapped': {'member_edit': {S.SLOT_DIR + 'root.img': b'evil root'}},
            # code-lulu probe 2: hardware_qualified absent (no coercion to false)
            'qualification absent': {'desc_over': {'hardware_qualified': None}},
            'qualification as 0': {'desc_over': {'hardware_qualified': 0}},
            # code-lulu probe 3: a duplicate descriptor field
            'duplicate descriptor key': {'desc_raw': duplicate_key},
            'noncanonical descriptor': {'desc_raw': lambda d: json.dumps(d).encode()},
            'archive file differs': {'archive_tamper': True},
            'manifest hash wrong': {'manifest_lie': S.SLOT_DIR + 'root.img'},
            'unlisted member': {'extra_members': [('tools/evil.sh', b'#!/bin/sh\n')]},
            'duplicate member': {'dup_member': S.SLOT_DIR + 'initrd'},
            'link member': {'symlink': 'image/link'},
            'unsafe member name': {'extra_members': [('../escape', b'x')]},
            'SHA256SUMS wrong': {'sums_edit': bad_sums},
            'flat copy differs': {'flat_tamper': 'initrd'},
            'slot tag differs': {'slot_over': {'tag': 'lumenos-os-9.1.1'}},
            'slot version differs': {'slot_over': {'version': '9.1.1'}},
            'slot kernel not ab1': {'slot_over': {'kernel_release': BASE_KERNEL}},
            'slot kernel is another ab1': {'slot_over': {'kernel_release': '6.18.61-lumenos-cma256-ab1'},
                                           'receipt_over': {'kernel': {'kernel_release': '6.18.61-lumenos-cma256-ab1'}}},
            'receipt image receipts subset': {'receipt_over': {'image_receipts': {
                'build-components.json': dig(b'{"build-components.json": 1}')}}},
            'receipt image receipts superset': {'receipt_over': {'image_receipts': {
                n: dig(('{"%s": 1}' % n).encode()) for n in S.DESCRIPTOR_RECEIPTS}}},
            'descriptor extra key': {'desc_over': {'extra': 1}},
            'descriptor lacks boot': {'desc_over': {'boot': None}},
            'descriptor lacks scope': {'desc_over': {'scope': None}},
            'descriptor scope differs': {'desc_over': {'scope': 'qualified'}},
            'descriptor parent rootfs': {'desc_over': {'parent_rootfs_sha256': '0' * 64}},
            'descriptor published': {'desc_over': {'github': {'repository': 'example/lumenos', 'tag': TAG,
                                                              'asset': ASSET, 'published': True}}},
            'descriptor github extra key': {'desc_over': {'github': {'repository': 'example/lumenos', 'tag': TAG,
                                                                     'asset': ASSET, 'published': False, 'x': 1}}},
            'descriptor rootfs lacks xz': {'desc_over': {'rootfs': {'bytes': 4096, 'sha256': sha(b'rootfs')}}},
            'descriptor boot differs from archive': {'desc_over': {'boot': dig(b'other boot')}},
            'descriptor xz differs from archive': {'desc_over': {'rootfs': OTHER_XZ}, 'receipt_over': {'rootfs': OTHER_XZ}},
            'descriptor kernel differs from manifest': {'desc_over': {'kernel_release': '6.18.61-lumenos-cma256'},
                                                        'slot_over': {'kernel_release': '6.18.61-lumenos-cma256-ab1'},
                                                        'receipt_over': {'kernel': {'kernel_release': '6.18.61-lumenos-cma256-ab1'}}},
            'descriptor receipt differs from archive': {'desc_over': {'receipts': {
                n: dig(b'other') for n in S.DESCRIPTOR_RECEIPTS}}},
            'receipt slot.json differs': {'receipt_over': {'slot_json': dig(b'other')}},
            'receipt rootfs differs': {'receipt_over': {'rootfs': {'bytes': 4096, 'sha256': sha(b'x')}}},
            'receipt tag differs': {'receipt_over': {'tag': 'lumenos-os-9.1.1'}},
            'receipt commit differs': {'receipt_over': {'source_commit': 'f' * 40}},
            'receipt kernel differs': {'receipt_over': {'kernel': {'kernel_release': '6.1-ab1'}}},
            'receipt files differ': {'receipt_over': {'files': {'Image': dig(b'x')}}},
            'receipt qualified': {'receipt_over': {'hardware_qualified': True}},
            'receipt image receipt differs': {'receipt_over': {'image_receipts': {
                'build-components.json': dig(b'other'),
                'rootfs-layout.json': dig(b'{"rootfs-layout.json": 1}')}}},
            'receipt debug flavor': {'receipt_over': {'image_flavor': 'debug'}},
        }
        for label, kw in cases.items():
            with self.subTest(label):
                root, _ = self.cand(**kw)
                with self.assertRaises(S.Refused):
                    S.build(root, VERSION)
        root, _ = self.cand()
        for bad in ('9.1', 'v9.1.2', '09.1.2', '', '9.1.2\n'):
            with self.subTest(version=bad), self.assertRaises(S.Refused):
                S.build(root, bad)

    def test_main_writes_canonical_once_and_never_overwrites(self):
        root, _ = self.cand()
        out = self.tmp / 'release-statement.json'
        args = ['--candidate', str(root), '--version', VERSION, '--out', str(out)]
        self.assertEqual(S.main(args), 0)
        first = out.read_bytes()
        self.assertEqual(first, S.canonical(json.loads(first)))
        self.assertEqual(S.main(args), 1)
        self.assertEqual(out.read_bytes(), first)

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'ssh-keygen not installed')
    def test_signed_statement_verifies_only_in_its_namespace_and_for_trusted_keys(self):
        root, _ = self.cand()
        out = self.tmp / 'release-statement.json'
        S.main(['--candidate', str(root), '--version', VERSION, '--out', str(out)])

        def keypair(name):
            key = self.tmp / name
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', key], check=True)
            pub = (self.tmp / (name + '.pub')).read_text().split()
            signers = self.tmp / (name + '.allowed_signers')
            signers.write_text('fork-release namespaces="lumenos-release" %s %s\n' % (pub[0], pub[1]))
            return key, signers
        key, signers = keypair('key')
        _, stranger = keypair('stranger')
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', key, '-n', 'lumenos-release', out],
                       check=True, capture_output=True)

        def verify(namespace, data, allowed=signers):
            return subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', allowed, '-I', 'fork-release',
                                   '-n', namespace, '-s', str(out) + '.sig'],
                                  input=data, capture_output=True).returncode

        self.assertEqual(verify('lumenos-release', out.read_bytes()), 0)
        self.assertNotEqual(verify('lumenos-os-update', out.read_bytes()), 0)
        self.assertNotEqual(verify('lumenos-release', out.read_bytes().replace(b'9.1.2', b'9.1.3')), 0)
        self.assertNotEqual(verify('lumenos-release', out.read_bytes(), stranger), 0)


if __name__ == '__main__':
    unittest.main()
