#!/usr/bin/env python3
"""Turn a FRESH full build (scripts/build-system.sh --mode image) into a candidate.

    make-candidate.py --build WORK --out OUT --source-commit SHA [--tag TAG]
                      [--repository ril3y/lumenos] [--without-slot]

WORK is build-system.sh's --work: image/dist, kernel/dist, dist (the installer bundle),
ab-slot/ and ab-slot-build.json. OUT must not exist. Written to OUT:

  lumenos-mirror-TAG.tar           the installer archive (scripts/package-download.py)
  lumenos-mirror-TAG.release.json  package-download's record of it
  candidate-descriptor.json        the agreed fresh-build shape (unchanged, see below)
  ab-slot-descriptor.json          the A/B slot set, pinned by sha256 (sibling file)
  ab-slot-build.json               the slot build receipt (byte copy)
  ab-slot/                         slot.json, Image, imx8mm-mirror.dtb, initrd, root.img

candidate-descriptor.json keeps the shape lemonshatter parses strictly (code-lulu,
2026-12-24): parent_rootfs_sha256 null and exactly the five base receipts
{build-components, artifact-manifest, rootfs-layout, ui-component, web-component};
no offline-rootfs-derivation receipt is fabricated and no key is added. The slot set is
a separate file, ab-slot-descriptor.json, so a strict parser that does not know it
is unaffected. It must be pinned by its own exact-byte sha256, like the candidate.

Binding, all before anything is reported:
- image/dist: release flavor, receipts present, the compressed rootfs expands to
  rootfs-layout.json, and build-components.json records --source-commit with a
  clean tree (build-image.sh writes this from `git rev-parse HEAD`);
- the archive actually written is re-opened: every member is hashed from the tar
  stream and must equal its release-manifest entry, and the image/ and kernel/
  members must equal image/dist and kernel/dist file for file. A bundle in dist/
  from another build (debug, older, mixed) is refused, whatever its own manifest says;
- the slot: ab-slot-build.json, slot.json and the slot files agree with each other,
  name this image's rootfs sha256, the same commit and an -ab1 kernel.
On any refusal OUT is removed. No publication, device access or rebuild;
image/publish-candidate.sh publishes (owner approval required).
"""
import argparse
import hashlib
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
COMMIT = re.compile('[0-9a-f]{40}')
TAG = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')
SCOPE = 'generic image; no per-unit firmware, settings or keys; not hardware qualified'
SLOT_SCOPE = 'A/B slot (layout ab-1) built from the candidate rootfs; generic, not hardware qualified'


def sha(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def record(path):
    return {'bytes': Path(path).stat().st_size, 'sha256': sha(path)}


def xz_expands_to(path, expected):
    digest = hashlib.sha256()
    with subprocess.Popen(['xz', '-dc', str(path)], stdout=subprocess.PIPE) as proc:
        while chunk := proc.stdout.read(1 << 20):
            digest.update(chunk)
    return proc.returncode == 0 and digest.hexdigest() == expected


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
    layout = json.loads((image / 'rootfs-layout.json').read_text())
    if not xz_expands_to(image / 'mirror-rootfs.img.xz', layout['sha256']):
        raise ValueError('compressed rootfs does not expand to rootfs-layout.json')
    return components, layout


def bind_archive(archive, release, image, kernel, layout, source_commit):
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
    listed = manifest.get('files') or {}
    if set(got) != set(listed) | {'release-manifest.json', 'SHA256SUMS'}:
        raise ValueError('archive inventory differs from its release manifest')
    bad = sorted(n for n in listed if got[n] != listed[n])
    if bad:
        raise ValueError('archive members differ from their release manifest: %s' % bad[:5])
    for prefix, directory, subtrees in (('image/', image, ()), ('kernel/', kernel, ('LICENSES',))):
        archived = {n[len(prefix):]: h for n, h in got.items() if n.startswith(prefix)}
        bad = differences(tree(directory, subtrees), archived)
        if bad:
            raise ValueError('archive %s is not this build\'s %s (mixed or stale bundle): %s'
                             % (prefix, directory, bad[:6]))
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


def make(build, out, tag, repository, source_commit, with_slot=True):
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
        slot = (slot_dir, *check_slot(slot_dir, slot_receipt, layout, image, source_commit, tag))
        tag = tag or slot[3]['tag']
    if tag is None or not TAG.fullmatch(tag) or tag.lower() == 'latest':
        raise ValueError('a fixed --tag is required')
    out.mkdir(parents=True)
    try:
        return write(out, image, kernel, bundle, tag, repository, source_commit, components, layout, slot)
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise


def write(out, image, kernel, bundle, tag, repository, source_commit, components, layout, slot):
    archive = out / ('lumenos-mirror-%s.tar' % tag)
    subprocess.run([sys.executable, '-I', str(REPO / 'scripts/package-download.py'), '--bundle', str(bundle),
                    '--archive', str(archive), '--repository', repository, '--tag', tag],
                   check=True, stdout=subprocess.DEVNULL)
    release = json.loads((out / ('lumenos-mirror-%s.release.json' % tag)).read_text())
    if release.get('sha256') != sha(archive) or release.get('bytes') != archive.stat().st_size:
        raise ValueError('archive does not match its release record')
    manifest = bind_archive(archive, release, image, kernel, layout, source_commit)
    descriptor = {
        'schema': 1, 'kind': 'lumenos-generic-image-candidate',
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
    (out / 'candidate-descriptor.json').write_text(json.dumps(descriptor, indent=2, sort_keys=True) + '\n')
    result = {'candidate_descriptor_sha256': sha(out / 'candidate-descriptor.json'),
              'archive_sha256': release['sha256'], 'rootfs_sha256': layout['sha256'], 'tag': tag}
    if slot is not None:
        slot_dir, receipt, receipt_raw, slot_json, slot_raw = slot
        target = out / 'ab-slot'
        target.mkdir()
        (target / 'slot.json').write_bytes(slot_raw)
        for name in SLOT_FILES:
            shutil.copyfile(slot_dir / name, target / name)
            if record(target / name) != slot_json['files'][name]:
                raise ValueError('copied slot file %s changed' % name)
        (out / 'ab-slot-build.json').write_bytes(receipt_raw)
        ab = {
            'schema': 1, 'kind': 'lumenos-ab-slot-candidate', 'layout': LAYOUT,
            'candidate': {'repository': release['repository'], 'tag': tag, 'asset': release['asset'],
                          'archive_sha256': release['sha256'],
                          'release_manifest_sha256': release['release_manifest_sha256'],
                          'rootfs_sha256': layout['sha256'], 'source_commit': source_commit},
            'slot': {'tag': slot_json['tag'], 'kernel_release': slot_json['kernel_release'],
                     'kernel_profile': receipt['kernel']['profile'],
                     'source_rootfs_sha256': slot_json['source_rootfs_sha256'],
                     'slot_json': {'bytes': len(slot_raw), 'sha256': hashlib.sha256(slot_raw).hexdigest()},
                     'files': {name: slot_json['files'][name] for name in SLOT_FILES}},
            'receipt': {'name': 'ab-slot-build.json', 'bytes': len(receipt_raw),
                        'sha256': hashlib.sha256(receipt_raw).hexdigest()},
            'hardware_qualified': False,
            'scope': SLOT_SCOPE}
        (out / 'ab-slot-descriptor.json').write_text(json.dumps(ab, indent=2, sort_keys=True) + '\n')
        result['ab_slot_descriptor_sha256'] = sha(out / 'ab-slot-descriptor.json')
        result['slot_json_sha256'] = ab['slot']['slot_json']['sha256']
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--build', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--tag', help='release tag; default the slot tag (build-system.sh --tag)')
    parser.add_argument('--repository', default='ril3y/lumenos')
    parser.add_argument('--source-commit', required=True, help='exact 40-hex commit the build ran from')
    parser.add_argument('--without-slot', action='store_true', help='a candidate with no A/B slot set')
    args = parser.parse_args(argv)
    try:
        result = make(args.build, args.out, args.tag, args.repository, args.source_commit, not args.without_slot)
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.CalledProcessError) as error:
        print('make-candidate FAILED: %s' % error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
