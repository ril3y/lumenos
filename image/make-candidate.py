#!/usr/bin/env python3
"""Turn a FRESH full build (scripts/build-system.sh --mode image) into a candidate.

    make-candidate.py --build WORK --out OUT --source-commit SHA [--tag TAG]
                      [--repository ril3y/lumenos] [--without-slot] [--installer-format 1|2]

WORK is build-system.sh's --work: image/dist, kernel/dist, ab-slot/, ab-slot-build.json and
dist (the installer bundle, which build-system.sh makes AFTER the slot, carrying it as
image/ab-slot/ and image/ab-slot-build.json). OUT must not exist. Written to OUT:

  lumenos-mirror-TAG.tar           the installer archive (scripts/package-download.py); it holds
                                   image/ab-slot/{slot.json,Image,imx8mm-mirror.dtb,initrd,root.img}
                                   and image/ab-slot-build.json, each pinned in release-manifest.json
  lumenos-mirror-TAG.release.json  package-download's record of it
  candidate-descriptor.json        the agreed fresh-build shape (unchanged, see below)
  ab-slot-descriptor.json          informational slot summary for channel tooling (not a pin)
  ab-slot/                         flat copies of the five archived slot files, extracted from
                                   the archive, for make-os-channel.py --candidate and publishing

The installer's authority for the slot set is the archive: candidate-descriptor.json pins the
archive and its release-manifest.json, whose entries pin every image/ab-slot* member. No
second pin is needed and ab-slot-descriptor.json carries none of that authority.

candidate-descriptor.json keeps the shape lemonshatter parses strictly (code-lulu,
2026-12-24): parent_rootfs_sha256 null and exactly the five base receipts
{build-components, artifact-manifest, rootfs-layout, ui-component, web-component};
no offline-rootfs-derivation receipt is fabricated and no key is added.
hardware_qualified stays false in both descriptors: the slot checks below are offline
layout admission (ab-slot-descriptor.json lists them as layout_admitted), not a boot test.

Explicit format 2 requires a fresh full A/B build and a schema-2 bundle, substitutes archive-authenticated
image/external-ab-slot.json for the five embedded slot copies and emits schema-2 descriptor/record.
It is producer-only and publication is hard-disabled until the reviewed installer bridge ships.
See docs/candidate-format2-producer.md. Default format 1 retains the contract above.

Binding, all before anything is reported:
- image/dist: release flavor, receipts present, rootfs-layout.json is a schema-1 ext4
  layout (whole blocks, within 8 GiB), the compressed rootfs expands to exactly its bytes
  (counted while streaming; refused the moment it runs past), with that ext4 superblock
  geometry and its sha256, and build-components.json records --source-commit with a
  clean tree (build-image.sh writes this from `git rev-parse HEAD`);
- the archive actually written is re-opened: every member is hashed from the tar
  stream and must equal its release-manifest entry, and the image/ and kernel/
  members must equal image/dist (plus the slot set and receipt under image/) and
  kernel/dist file for file. A bundle in dist/
  from another build (debug, older, mixed) is refused, whatever its own manifest says;
- the slot: ab-slot-build.json, slot.json and the slot files agree with each other,
  name this image's rootfs sha256, the same commit and an -ab1 kernel.
On any refusal OUT is removed. No publication, device access or rebuild;
image/publish-candidate.sh publishes (owner approval required).
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile

REPO = Path(__file__).resolve().parents[1]
RECEIPTS = ('build-components.json', 'artifact-manifest.json', 'rootfs-layout.json',
            'ui-component.json', 'web-component.json')
SLOT_FILES = ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')
LAYOUT = 'ab-1'
HEX64 = re.compile('[0-9a-f]{64}')
# rootfs-layout.json (image/rootfs-receipt.py) and its bounds: ext4 block sizes 1 KiB..64 KiB,
# and at most 8 GiB expanded (build-image.sh makes 3500 MiB; the Mirror's userdata is ~10 GiB).
LAYOUT_KEYS = frozenset({'schema', 'filesystem', 'bytes', 'block_bytes', 'sha256'})
EXT4_BLOCKS = tuple(1024 << shift for shift in range(7))
MAX_ROOT_BYTES = 8 * 1024 ** 3
COMMIT = re.compile('[0-9a-f]{40}')
TAG = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')
SCOPE = 'generic image; no per-unit firmware, settings or keys; not hardware qualified'
# The slot set travels INSIDE the archive under image/, so release-manifest.json (pinned by the
# candidate descriptor's release_manifest_sha256 and the archive sha256) authenticates it.
SLOT_MEMBER = 'image/ab-slot/%s'
AB_TOOLS = 'tools/ab-1/'   # the ab-1 installer's executable closure (image/ab/host-tools.py)
RECEIPT_MEMBER = 'image/ab-slot-build.json'
AB_AUTHORITY = ('informational: the slot set and its receipt are members of the candidate archive '
                '(image/ab-slot/, image/ab-slot-build.json), authenticated by its release-manifest.json; '
                'this file is not a pin')
# What make-candidate checked offline, as distinct from hardware qualification (not done).
LAYOUT_ADMITTED = (
    'slot.json is schema 1, layout ab-1, and lists exactly Image, imx8mm-mirror.dtb, initrd, root.img',
    'every slot file matches slot.json by bytes and sha256',
    'the slot was built from this candidate\'s release rootfs (sha256, bytes, compressed sha256)',
    'kernel_release ends in -ab1 and matches the slot build receipt',
    'the slot build receipt names this source commit, tag and image receipts')
SLOT_SCOPE = ('A/B slot (layout ab-1) built from the candidate rootfs; admitted by the offline layout checks '
              'above only; never booted on a Mirror: hardware_qualified false')


def sha(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def record(path):
    return {'bytes': Path(path).stat().st_size, 'sha256': sha(path)}


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ROOTFS = _load('candidate_rootfs_receipt', 'image/rootfs-receipt.py')
FMT = _load('candidate_format', 'image/candidate-format.py')


def check_layout(layout):
    """rootfs-layout.json as image/rootfs-receipt.py writes it, within the Mirror's bounds."""
    if not isinstance(layout, dict) or not LAYOUT_KEYS <= set(layout) <= LAYOUT_KEYS | {'scope'}:
        raise ValueError('rootfs-layout.json must have exactly %s (and scope)' % ', '.join(sorted(LAYOUT_KEYS)))
    size, block = layout['bytes'], layout['block_bytes']
    if type(layout['schema']) is not int or layout['schema'] != 1 or layout['filesystem'] != 'ext4':
        raise ValueError('rootfs-layout.json is not a schema-1 ext4 layout')
    if type(block) is not int or block not in EXT4_BLOCKS:
        raise ValueError('rootfs-layout.json block_bytes %r is not an ext4 block size' % (block,))
    if type(size) is not int or not 0 < size <= MAX_ROOT_BYTES or size % block:
        raise ValueError('rootfs-layout.json bytes %r is not a whole number of %d-byte blocks within %d'
                         % (size, block, MAX_ROOT_BYTES))
    if not isinstance(layout['sha256'], str) or not HEX64.fullmatch(layout['sha256']):
        raise ValueError('rootfs-layout.json sha256 is malformed')
    if not isinstance(layout.get('scope', ''), str):
        raise ValueError('rootfs-layout.json scope is malformed')
    return layout


def xz_expands_to(path, layout):
    """Stream-expand the rootfs: exactly layout['bytes'] (stopping as soon as it runs past),
    an ext4 superblock with that geometry, and layout['sha256']."""
    want, digest, got, head = layout['bytes'], hashlib.sha256(), 0, b''
    with subprocess.Popen(['xz', '-dc', '--', str(path)], stdout=subprocess.PIPE) as proc:
        try:
            while chunk := proc.stdout.read(1 << 20):
                got += len(chunk)
                if got > want:
                    raise ValueError('compressed rootfs expands past the %d bytes rootfs-layout.json declares'
                                     % want)
                if len(head) < 2048:
                    head += chunk[:2048 - len(head)]
                digest.update(chunk)
        except BaseException:
            proc.kill()
            raise
    if proc.returncode != 0:
        raise ValueError('compressed rootfs does not decompress (xz exit %d)' % proc.returncode)
    if got != want:
        raise ValueError('compressed rootfs expands to %d bytes; rootfs-layout.json declares %d' % (got, want))
    block, size = ROOTFS.geometry(head[1024:2048])
    if (block, size) != (layout['block_bytes'], want):
        raise ValueError('expanded rootfs ext4 geometry (%d x %d-byte blocks) differs from rootfs-layout.json'
                         % (size // block, block))
    if digest.hexdigest() != layout['sha256']:
        raise ValueError('compressed rootfs does not expand to rootfs-layout.json (sha256)')


def tree(directory, subtrees=()):
    """{relative path: sha256} for top-level regular files plus the named subtrees."""
    directory = Path(directory)
    files = {p.name: sha(p) for p in directory.iterdir() if p.is_file() and not p.is_symlink()}
    for name in subtrees:
        for p in sorted((directory / name).rglob('*')):
            if p.is_file() and not p.is_symlink():
                files[p.relative_to(directory).as_posix()] = sha(p)
    return files


def differences(want, got):
    return sorted(set(want) ^ set(got)) + sorted(n for n in set(want) & set(got) if want[n] != got[n])


def check_image(image, source_commit):
    for name in RECEIPTS:
        if not (image / name).is_file():
            raise ValueError('fresh build lacks receipt: ' + name)
    if (image / 'offline-rootfs-derivation.json').exists():
        raise ValueError('this is a derived build; use derive-from-parent.py, not make-candidate')
    components = json.loads((image / 'build-components.json').read_text())
    if components.get('image_flavor') != 'release':
        raise ValueError('only a release-flavor image can become a candidate (got %r)'
                         % components.get('image_flavor'))
    source = components.get('source') or {}
    if source.get('commit') != source_commit:
        raise ValueError('image was built from commit %r, not --source-commit %s' % (source.get('commit'), source_commit))
    if source.get('tree_clean') is not True:
        raise ValueError('image was built from a modified checkout')
    layout = check_layout(json.loads((image / 'rootfs-layout.json').read_text()))
    xz_expands_to(image / 'mirror-rootfs.img.xz', layout)
    return components, layout


def image_inventory(image, slot, installer_format=1, repository=None, tag=None):
    """{path under image/: sha256} the archive must hold: image/dist's files, plus the A/B slot
    set and its receipt (ab-slot/*, ab-slot-build.json) when the candidate has one."""
    want = tree(image)
    if slot is not None:
        slot_dir, receipt_path = slot
        if installer_format == 1:
            want.update({(SLOT_MEMBER % name)[len('image/'):]: sha(slot_dir / name) for name in ('slot.json', *SLOT_FILES)})
        else:
            raw = FMT.create(slot_dir, receipt_path, repository, tag)
            want[FMT.EXTERNAL[len('image/'):]] = hashlib.sha256(raw).hexdigest()
        want[RECEIPT_MEMBER[len('image/'):]] = sha(receipt_path)
    return want


def committed_blob(commit, name):
    """NAME's bytes at COMMIT in this repository, or None."""
    result = subprocess.run(['git', '-C', str(REPO), 'cat-file', 'blob', '%s:%s' % (commit, name)],
                            capture_output=True)
    return result.stdout if result.returncode == 0 else None


def reviewed_closure(source_commit):
    """The tools/ab-1 inventory of the reviewed source: every closure file in this tree must be
    byte-identical to --source-commit's (git object store), then the canonical closure is built."""
    host_tools = _load('ab_host_tools', 'image/ab/host-tools.py')
    for name in (*host_tools.FILES, 'image/ab/host-tools.py'):
        if committed_blob(source_commit, name) != (REPO / name).read_bytes():
            raise ValueError('%s in this tree is not --source-commit %s\'s (closure must be reviewed source)'
                             % (name, source_commit[:12]))
    return host_tools.expected_inventory()


def bind_archive(archive, release, image, kernel, layout, source_commit, slot=None, installer_format=1):
    """Hash what the archive really holds and require it to be this build."""
    with tarfile.open(archive, 'r:') as tar:
        members = tar.getmembers()
        if not members or any(not m.isreg() for m in members):
            raise ValueError('archive must hold regular files only')
        got = {}
        for member in members:
            if member.name in got:
                raise ValueError('archive member repeated: ' + member.name)
            with tar.extractfile(member) as stream:
                got[member.name] = hashlib.file_digest(stream, 'sha256').hexdigest()
        manifest_raw = tar.extractfile('release-manifest.json').read()
        archived_layout = json.loads(tar.extractfile('image/rootfs-layout.json').read())
        archived_components = json.loads(tar.extractfile('image/build-components.json').read())
    if hashlib.sha256(manifest_raw).hexdigest() != release['release_manifest_sha256']:
        raise ValueError('archived release manifest is not the one package-download recorded')
    manifest = json.loads(manifest_raw)
    if type(manifest.get('schema')) is not int or manifest['schema'] != installer_format or release.get('schema') != installer_format:
        raise ValueError('candidate/release manifest installer format differs')
    if installer_format == 2:
        FMT.check_manifest(manifest)
    listed = manifest.get('files') or {}
    if set(got) != set(listed) | {'release-manifest.json', 'SHA256SUMS'}:
        raise ValueError('archive inventory differs from its release manifest')
    bad = sorted(n for n in listed if got[n] != listed[n])
    if bad:
        raise ValueError('archive members differ from their release manifest: %s' % bad[:5])
    for prefix, directory, want in (('image/', image, image_inventory(image, slot, installer_format, release['repository'], release['tag'])),
                                    ('kernel/', kernel, tree(kernel, ('LICENSES',)))):
        archived = {n[len(prefix):]: h for n, h in got.items() if n.startswith(prefix)}
        bad = differences(want, archived)
        if bad:
            raise ValueError('archive %s is not this build\'s %s%s (mixed or stale bundle): %s'
                             % (prefix, directory, ' and A/B slot' if prefix == 'image/' and slot else '', bad[:6]))
    # The ab-1 installer executes tools/ab-1: for a slot candidate it must be exactly the closure
    # of the reviewed source this candidate is made from (image/ab/host-tools.py), file set and
    # bytes, closure.json included; without a slot there is none.
    tools = {n[len(AB_TOOLS):]: h for n, h in got.items() if n.startswith(AB_TOOLS)}
    want_tools = reviewed_closure(source_commit) if slot else {}
    bad = differences(want_tools, tools)
    if bad:
        raise ValueError('archive %s is not the reviewed ab-1 host-tool closure: %s' % (AB_TOOLS, bad[:6]))
    if (archived_layout.get('bytes'), archived_layout.get('sha256')) != (layout['bytes'], layout['sha256']):
        raise ValueError('archived rootfs-layout.json differs')
    if (archived_components.get('image_flavor') != 'release'
            or (archived_components.get('source') or {}).get('commit') != source_commit
            or archived_components.get('kernel_release') != manifest.get('kernelrelease')):
        raise ValueError('archived build-components.json is not this release build')
    return manifest


def check_slot(slot_dir, receipt_path, layout, image, source_commit, tag):
    receipt_raw = receipt_path.read_bytes()
    receipt = json.loads(receipt_raw)
    slot_raw = (slot_dir / 'slot.json').read_bytes()
    slot = json.loads(slot_raw)
    if receipt.get('schema') != 1 or receipt.get('kind') != 'lumenos-ab-slot-build' or receipt.get('layout') != LAYOUT:
        raise ValueError('ab-slot-build.json is not a schema-1 %s slot receipt' % LAYOUT)
    if receipt.get('image_flavor') != 'release':
        raise ValueError('slot was built from a %r image' % receipt.get('image_flavor'))
    if receipt.get('source_commit') != source_commit or slot.get('source_commit') != source_commit:
        raise ValueError('slot was not built from --source-commit %s' % source_commit)
    rootfs = receipt.get('rootfs') or {}
    if (rootfs.get('sha256'), rootfs.get('bytes'), slot.get('source_rootfs_sha256')) != (
            layout['sha256'], layout['bytes'], layout['sha256']):
        raise ValueError('slot root is not this candidate\'s rootfs')
    if rootfs.get('xz_sha256') != sha(image / 'mirror-rootfs.img.xz'):
        raise ValueError('slot was built from another compressed rootfs')
    for name, row in (receipt.get('image_receipts') or {}).items():
        if record(image / name) != row:
            raise ValueError('slot receipt names another %s' % name)
    if receipt.get('slot_json') != {'bytes': len(slot_raw), 'sha256': hashlib.sha256(slot_raw).hexdigest()}:
        raise ValueError('slot.json is not the one ab-slot-build.json recorded')
    kernel_release = slot.get('kernel_release')
    if (slot.get('schema') != 1 or slot.get('layout') != LAYOUT or not isinstance(kernel_release, str)
            or not kernel_release.endswith('-ab1') or (receipt.get('kernel') or {}).get('kernel_release') != kernel_release):
        raise ValueError('slot.json is not an %s slot on an ab1 kernel' % LAYOUT)
    if slot.get('tag') != receipt.get('tag') or (tag is not None and slot.get('tag') != tag):
        raise ValueError('slot tag %r differs from candidate tag %r' % (slot.get('tag'), tag))
    files = slot.get('files') or {}
    if sorted(files) != sorted(SLOT_FILES) or receipt.get('files') != files:
        raise ValueError('slot files differ between slot.json and ab-slot-build.json')
    for name in SLOT_FILES:
        if (slot_dir / name).is_symlink() or record(slot_dir / name) != files[name]:
            raise ValueError('slot file %s does not match slot.json' % name)
    return receipt, receipt_raw, slot, slot_raw


def make(build, out, tag, repository, source_commit, with_slot=True, installer_format=1):
    if type(installer_format) is not int or installer_format not in (1, 2):
        raise ValueError("unsupported installer format")
    if installer_format == 2 and not with_slot:
        raise ValueError("format 2 requires a full fresh A/B slot")
    build, out = Path(build).resolve(strict=True), Path(out).absolute()
    image, kernel, bundle = build / 'image' / 'dist', build / 'kernel' / 'dist', build / 'dist'
    slot_dir, slot_receipt = build / 'ab-slot', build / 'ab-slot-build.json'
    if not COMMIT.fullmatch(source_commit or ''):
        raise ValueError('source commit must be 40 lowercase hex')
    if out.exists():
        raise ValueError('output directory must be fresh: %s' % out)
    components, layout = check_image(image, source_commit)
    slot = None
    if with_slot:
        if not slot_dir.is_dir() or not slot_receipt.is_file():
            raise ValueError('build has no A/B slot (WORK/ab-slot, WORK/ab-slot-build.json); '
                             'run build-system.sh --mode slot, or pass --without-slot')
        slot = (slot_dir, slot_receipt, *check_slot(slot_dir, slot_receipt, layout, image, source_commit, tag))
        tag = tag or slot[4]['tag']
    if tag is None or not TAG.fullmatch(tag) or tag.lower() == 'latest':
        raise ValueError('a fixed --tag is required')
    if installer_format == 2:
        FMT.identity(repository, tag, slot[4])
    out.mkdir(parents=True)
    try:
        return write(out, image, kernel, bundle, tag, repository, source_commit, components, layout, slot, installer_format)
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise


def write(out, image, kernel, bundle, tag, repository, source_commit, components, layout, slot, installer_format=1):
    archive = out / ('lumenos-mirror-%s.tar' % tag)
    subprocess.run([sys.executable, '-I', str(REPO / 'scripts/package-download.py'), '--bundle', str(bundle),
                    '--archive', str(archive), '--repository', repository, '--tag', tag, '--installer-format', str(installer_format)],
                   check=True, stdout=subprocess.DEVNULL)
    release_raw = (out / ('lumenos-mirror-%s.release.json' % tag)).read_bytes()
    release = FMT.strict(release_raw) if installer_format == 2 else json.loads(release_raw)
    if installer_format == 2 and set(release) != {'schema', 'repository', 'tag', 'asset', 'bytes', 'sha256', 'release_manifest_sha256'}:
        raise ValueError('format-2 download record fields differ')
    if release.get('sha256') != sha(archive) or release.get('bytes') != archive.stat().st_size:
        raise ValueError('archive does not match its release record')
    manifest = bind_archive(archive, release, image, kernel, layout, source_commit,
                            None if slot is None else (slot[0], slot[1]), installer_format)
    descriptor = {
        'schema': installer_format, 'kind': 'lumenos-generic-image-candidate',
        'github': {'repository': release['repository'], 'tag': release['tag'], 'asset': release['asset'],
                   'published': False},
        'archive': {'bytes': release['bytes'], 'sha256': release['sha256']},
        'release_manifest_sha256': release['release_manifest_sha256'],
        'rootfs': {'bytes': layout['bytes'], 'sha256': layout['sha256'],
                   'xz_bytes': (image / 'mirror-rootfs.img.xz').stat().st_size,
                   'xz_sha256': sha(image / 'mirror-rootfs.img.xz')},
        'boot': record(image / 'mirror-boot.img'),
        'kernel_release': manifest['kernelrelease'],
        'source_commit': source_commit, 'parent_rootfs_sha256': None,
        'receipts': {name: record(image / name) for name in RECEIPTS},
        'hardware_qualified': False,
        'scope': SCOPE}
    if descriptor['kernel_release'] != components['kernel_release']:
        raise ValueError('bundle kernel release differs from the image')
    if installer_format == 2:
        raw = FMT.create(slot[0], slot[1], repository, tag)
        descriptor['ab_slot_source'] = {'kind': 'external-ab-slot', 'member': FMT.EXTERNAL, **FMT.pin(raw)}
    (out / 'candidate-descriptor.json').write_text(json.dumps(descriptor, indent=2, sort_keys=True) + '\n')
    result = {'candidate_descriptor_sha256': sha(out / 'candidate-descriptor.json'),
              'archive_sha256': release['sha256'], 'rootfs_sha256': layout['sha256'], 'tag': tag}
    if slot is not None:
        _, _, receipt, receipt_raw, slot_json, slot_raw = slot
        # Flat copies for OS-channel tooling (make-os-channel.py --candidate, publish-candidate.sh),
        # taken from the archive just bound, never from the build tree.
        target = out / 'ab-slot'
        target.mkdir()
        members = {}
        with tarfile.open(archive, 'r:') as tar:
            external = FMT.check_external(tar.extractfile(FMT.EXTERNAL).read()) if installer_format == 2 else None
            for name in ('slot.json', *SLOT_FILES):
                if installer_format == 1:
                    member = SLOT_MEMBER % name
                    with tar.extractfile(member) as stream, open(target / name, 'xb') as copy:
                        shutil.copyfileobj(stream, copy)
                    members[member] = record(target / name)
                    if members[member]['sha256'] != manifest['files'][member]:
                        raise ValueError('extracted slot file %s changed' % name)
                else:
                    # Flat data is separate from the archive inventory. The archive
                    # pins the external metadata which pins these five source bytes.
                    with open(slot[0] / name, 'rb') as stream, open(target / name, 'xb') as copy:
                        shutil.copyfileobj(stream, copy)
                    if FMT.file_pin(target/name) != external['slot_files'][name]:
                        raise ValueError('external flat slot file changed: ' + name)
            members[RECEIPT_MEMBER] = {'bytes': len(receipt_raw), 'sha256': manifest['files'][RECEIPT_MEMBER]}
            if installer_format == 2:
                members[FMT.EXTERNAL] = FMT.pin(tar.extractfile(FMT.EXTERNAL).read())
        if (target / 'slot.json').read_bytes() != slot_raw or any(
                record(target / n) != slot_json['files'][n] for n in SLOT_FILES):
            raise ValueError('authenticated slot set differs from the one checked')
        ab = {
            'schema': installer_format, 'kind': 'lumenos-ab-slot-candidate', 'layout': LAYOUT,
            'authority': AB_AUTHORITY if installer_format == 1 else 'informational: external slot files are pinned by archive-authenticated image/external-ab-slot.json; this file is not a pin',
            'candidate': {'repository': release['repository'], 'tag': tag, 'asset': release['asset'],
                          'archive_sha256': release['sha256'],
                          'release_manifest_sha256': release['release_manifest_sha256'],
                          'rootfs_sha256': layout['sha256'], 'source_commit': source_commit},
            'archive_members': members,
            'slot': {'tag': slot_json['tag'], 'kernel_release': slot_json['kernel_release'],
                     'kernel_profile': receipt['kernel']['profile'],
                     'source_rootfs_sha256': slot_json['source_rootfs_sha256'],
                     'slot_json': {'bytes': len(slot_raw), 'sha256': hashlib.sha256(slot_raw).hexdigest()},
                     'files': {name: slot_json['files'][name] for name in SLOT_FILES}},
            'receipt': {'name': RECEIPT_MEMBER, 'bytes': len(receipt_raw),
                        'sha256': hashlib.sha256(receipt_raw).hexdigest()},
            'layout_admitted': list(LAYOUT_ADMITTED),
            'hardware_qualified': False,
            'scope': SLOT_SCOPE}
        (out / 'ab-slot-descriptor.json').write_text(json.dumps(ab, indent=2, sort_keys=True) + '\n')
        result['ab_slot_descriptor_sha256'] = sha(out / 'ab-slot-descriptor.json')
        result['slot_json_sha256'] = ab['slot']['slot_json']['sha256']
    if installer_format == 2:
        # Re-admit the final output itself, including canonical descriptor and
        # external binding; source changes between earlier checks cannot report
        # an internally inconsistent successful candidate. No signing/execution.
        statement = _load('candidate_statement', 'image/make-release-statement.py')
        try:
            statement.build(out, slot[4]['version'])
        except statement.Refused as error:
            raise ValueError('final format-2 candidate refused: '+str(error)) from error
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--build', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--tag', help='release tag; default the slot tag (build-system.sh --tag)')
    parser.add_argument('--repository', default='ril3y/lumenos')
    parser.add_argument('--source-commit', required=True, help='exact 40-hex commit the build ran from')
    parser.add_argument('--without-slot', action='store_true', help='a candidate with no A/B slot set')
    parser.add_argument('--installer-format', type=int, choices=(1, 2), default=1)
    args = parser.parse_args(argv)
    try:
        result = make(args.build, args.out, args.tag, args.repository, args.source_commit, not args.without_slot, args.installer_format)
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.CalledProcessError) as error:
        print('make-candidate FAILED: %s' % error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
