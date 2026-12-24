#!/usr/bin/env python3
"""Turn a FRESH full build (scripts/build-system.sh) into a candidate archive + descriptor.

The derived path (image/derive-from-parent.py) writes its own descriptor with a parent
rootfs digest and six receipts. A fresh build has no parent, so this descriptor uses
the agreed explicit full-build shape (code-lulu, 2026-12-24):
  parent_rootfs_sha256: null
  receipts: exactly {build-components, artifact-manifest, rootfs-layout, ui-component,
            web-component}; no offline-rootfs-derivation receipt is fabricated.
Everything else matches derive's descriptor. No publication, device access or rebuild;
image/publish-candidate.sh publishes (owner approval required).

Usage: make-candidate.py --build WORK --out OUT --tag TAG [--repository ril3y/lumenos]
  WORK is build-system.sh's --work (has image/dist and dist/); OUT must not exist.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
RECEIPTS = ('build-components.json', 'artifact-manifest.json', 'rootfs-layout.json',
            'ui-component.json', 'web-component.json')


def sha(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def xz_expands_to(path, expected):
    proc = subprocess.Popen(['xz', '-dc', str(path)], stdout=subprocess.PIPE)
    digest = hashlib.sha256()
    while chunk := proc.stdout.read(1 << 20):
        digest.update(chunk)
    return proc.wait() == 0 and digest.hexdigest() == expected


def make(build, out, tag, repository, source_commit):
    build, out = Path(build).resolve(strict=True), Path(out).absolute()
    image, bundle = build / 'image' / 'dist', build / 'dist'
    if out.exists():
        raise ValueError('output directory must be fresh: %s' % out)
    for name in RECEIPTS:
        if not (image / name).is_file():
            raise ValueError('fresh build lacks receipt: ' + name)
    if (image / 'offline-rootfs-derivation.json').exists():
        raise ValueError('this is a derived build; use derive-from-parent.py, not make-candidate')
    components = json.loads((image / 'build-components.json').read_text())
    if components.get('image_flavor') != 'release':
        raise ValueError('only a release-flavor image can become a candidate (got %r)'
                         % components.get('image_flavor'))
    layout = json.loads((image / 'rootfs-layout.json').read_text())
    if not xz_expands_to(image / 'mirror-rootfs.img.xz', layout['sha256']):
        raise ValueError('compressed rootfs does not expand to rootfs-layout.json')
    out.mkdir(parents=True)
    archive = out / ('lumenos-mirror-%s.tar' % tag)
    subprocess.run([sys.executable, '-I', str(REPO / 'scripts/package-download.py'), '--bundle', str(bundle),
                    '--archive', str(archive), '--repository', repository, '--tag', tag], check=True)
    release = json.loads((out / ('lumenos-mirror-%s.release.json' % tag)).read_text())
    if release.get('sha256') != sha(archive) or release.get('bytes') != archive.stat().st_size:
        raise ValueError('archive does not match its release record')
    descriptor = {
        'schema': 1, 'kind': 'lumenos-generic-image-candidate',
        'github': {'repository': release['repository'], 'tag': release['tag'], 'asset': release['asset'],
                   'published': False},
        'archive': {'bytes': release['bytes'], 'sha256': release['sha256']},
        'release_manifest_sha256': release['release_manifest_sha256'],
        'rootfs': {'bytes': layout['bytes'], 'sha256': layout['sha256'],
                   'xz_bytes': (image / 'mirror-rootfs.img.xz').stat().st_size,
                   'xz_sha256': sha(image / 'mirror-rootfs.img.xz')},
        'boot': {'bytes': (image / 'mirror-boot.img').stat().st_size, 'sha256': sha(image / 'mirror-boot.img')},
        'kernel_release': components['kernel_release'],
        'source_commit': source_commit, 'parent_rootfs_sha256': None,
        'receipts': {name: {'bytes': (image / name).stat().st_size, 'sha256': sha(image / name)}
                     for name in RECEIPTS},
        'hardware_qualified': False,
        'scope': 'generic image; no per-unit firmware, settings or keys; not hardware qualified'}
    (out / 'candidate-descriptor.json').write_text(json.dumps(descriptor, indent=2, sort_keys=True) + '\n')
    return descriptor


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--build', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--tag', required=True)
    parser.add_argument('--repository', default='ril3y/lumenos')
    parser.add_argument('--source-commit', required=True, help='exact 40-hex commit the build ran from')
    args = parser.parse_args(argv)
    try:
        if len(args.source_commit) != 40 or any(c not in '0123456789abcdef' for c in args.source_commit):
            raise ValueError('source commit must be 40 lowercase hex')
        d = make(args.build, args.out, args.tag, args.repository, args.source_commit)
        print(json.dumps({'archive_sha256': d['archive']['sha256'], 'rootfs_sha256': d['rootfs']['sha256']}))
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print('make-candidate FAILED: %s' % error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
