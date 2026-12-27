#!/usr/bin/env python3
"""Build the A/B slot for a finished image build and write its receipt.

    image/ab/build-release-slot.py --image-dist WORK/image/dist --kernel-dist WORK/ab-kernel/dist \\
        --tag TAG [--expect-commit SHA] --out WORK/ab-slot --receipt WORK/ab-slot-build.json

scripts/build-system.sh runs this after the image: the slot root comes from the SAME
mirror-rootfs.img.xz the flash image ships (pinned by rootfs-layout.json), and the
kernel is a separate ab1-profile build (kernel/config/profiles.json; build-slot.py
refuses anything else). Steps:

 1. Check the image dist: rootfs-layout.json, build-components.json (flavor and the
    recorded source commit; --expect-commit must match it).
 2. Check the kernel dist offline (scripts/check-kernel-build.py, every artifact hash in
    kernel-build.json, kernelrelease ends -ab1).
 3. Run image/ab/build-slot.py.
 4. Re-hash the slot: slot.json must list exactly Image, imx8mm-mirror.dtb, initrd and
    root.img with the bytes on disk, the image's rootfs sha256, this kernel release,
    the tag and the same source commit.
 5. Write the receipt (schema 1, kind lumenos-ab-slot-build) binding all of the above.

No device access, no publication, no mounts (build-slot.py uses fakeroot).
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

REPO = Path(__file__).resolve().parents[2]
BUILD_SLOT = REPO / 'image/ab/build-slot.py'
CHECK_KERNEL = REPO / 'scripts/check-kernel-build.py'
LAYOUT = 'ab-1'
VERSION = re.compile(r'^([0-9]+)\.([0-9]+)\.([0-9]+)(?:-([0-9A-Za-z.]+))?$')   # lumenos-update's VERSION_RE
SLOT_FILES = ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')
AB_SUFFIX = '-ab1'
_spec = importlib.util.spec_from_file_location('build_slot', BUILD_SLOT)
SLOT = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SLOT)
TAG = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')
COMMIT = re.compile('[0-9a-f]{40}')


def sha(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def record(path):
    return {'bytes': Path(path).stat().st_size, 'sha256': sha(path)}


def check_kernel(kernel_dist, profile):
    subprocess.run([sys.executable, '-I', str(CHECK_KERNEL), '--directory', str(kernel_dist),
                    '--profile', profile], check=True, stdout=subprocess.DEVNULL)


def run_build_slot(rootfs, rootfs_sha256, kernel_dist, tag, out, version):
    subprocess.run([sys.executable, '-I', str(BUILD_SLOT), '--rootfs', str(rootfs),
                    '--rootfs-sha256', rootfs_sha256, '--kernel-dist', str(kernel_dist),
                    '--tag', tag, '--version', version, '--out', str(out)], check=True)


def slot_version(version, commit):
    """The OS release version the slot records: the given semver, else 0.0.0-dev.<commit12>, a
    prerelease that sorts below every release, so a dev install accepts any real release and a
    release install never "updates" back to a dev build."""
    version = version or '0.0.0-dev.' + commit[:12]
    if not VERSION.fullmatch(version):
        raise ValueError('slot version must be MAJOR.MINOR.PATCH[-PRERELEASE]: %r' % version)
    return version


def inputs(image_dist, kernel_dist, tag, expect_commit):
    image_dist, kernel_dist = Path(image_dist), Path(kernel_dist)
    if not TAG.fullmatch(tag) or tag.lower() == 'latest':
        raise ValueError('slot tag must be a fixed release tag')
    components = json.loads((image_dist / 'build-components.json').read_text())
    layout = json.loads((image_dist / 'rootfs-layout.json').read_text())
    source = components.get('source') or {}
    commit = source.get('commit')
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise ValueError('image build-components.json records no source commit')
    if expect_commit is not None and commit != expect_commit:
        raise ValueError('image was built from %s, not %s' % (commit, expect_commit))
    if components.get('image_flavor') not in ('release', 'debug'):
        raise ValueError('image build-components.json records no image flavor')
    if not isinstance(layout.get('sha256'), str) or not re.fullmatch('[0-9a-f]{64}', layout['sha256']):
        raise ValueError('rootfs-layout.json has no sha256')
    rootfs = image_dist / 'mirror-rootfs.img.xz'
    if not rootfs.is_file() or rootfs.is_symlink():
        raise ValueError('image dist has no mirror-rootfs.img.xz')
    kernel = json.loads((kernel_dist / 'kernel-build.json').read_text())
    release = (kernel_dist / 'kernelrelease').read_text().strip()
    if kernel.get('state') != 'compiled-and-offline-checked' or kernel.get('kernelrelease') != release:
        raise ValueError('kernel dist is not a finished, checked source build')
    if not release.endswith(AB_SUFFIX):
        raise ValueError('kernel %s is not an ab1-profile build' % release)
    for name, want in (kernel.get('artifacts') or {}).items():
        path = kernel_dist / name
        if Path(name).is_absolute() or '..' in Path(name).parts or path.is_symlink() or sha(path) != want:
            raise ValueError('kernel artifact mismatch: ' + name)
    for name in ('Image', 'imx8mm-mirror.dtb'):
        if name not in (kernel.get('artifacts') or {}):
            raise ValueError('kernel-build.json does not pin ' + name)
    return components, layout, kernel, release, commit, rootfs


def slot_root_file(root_img, rel):
    """Bytes of one regular file inside the built squashfs root, or None if absent."""
    listing = subprocess.run(['unsquashfs', '-lls', str(root_img), rel], capture_output=True, text=True, check=True).stdout
    if not any(line.startswith('-') and line.endswith('squashfs-root/' + rel) for line in listing.splitlines()):
        return None
    return subprocess.run(['unsquashfs', '-cat', str(root_img), rel], capture_output=True, check=True).stdout


def check_control_pins(root_img):
    """The slot root's control backend must pin the os updater/abctl bytes the slot carries."""
    bad = SLOT.control_pin_mismatches(lambda rel: slot_root_file(root_img, rel))
    if bad is None:
        raise ValueError('slot root has no control backend (%s)' % SLOT.CONTROL_BACKEND)
    if bad:
        raise ValueError('slot root files differ from the control backend os pins: %s' % ', '.join(bad))


def verify_slot(out, tag, release, layout, commit, version=None):
    out = Path(out)
    raw = (out / 'slot.json').read_bytes()
    slot = json.loads(raw)
    if slot.get('schema') != 1 or slot.get('layout') != LAYOUT or slot.get('tag') != tag:
        raise ValueError('slot.json is not a schema-1 %s slot for tag %s' % (LAYOUT, tag))
    if version is not None and slot.get('version') != version:
        raise ValueError('slot.json version %r is not %s' % (slot.get('version'), version))
    if slot.get('kernel_release') != release:
        raise ValueError('slot kernel %r is not the ab1 kernel %s' % (slot.get('kernel_release'), release))
    if slot.get('source_rootfs_sha256') != layout['sha256']:
        raise ValueError('slot root was not built from this image rootfs')
    if slot.get('source_commit') != commit:
        raise ValueError('slot was built from commit %r, image from %s' % (slot.get('source_commit'), commit))
    files = slot.get('files') or {}
    if sorted(files) != sorted(SLOT_FILES):
        raise ValueError('slot.json must list exactly ' + ', '.join(SLOT_FILES))
    for name in SLOT_FILES:
        if (out / name).is_symlink() or record(out / name) != files[name]:
            raise ValueError('slot file %s does not match slot.json' % name)
    extra = sorted(p.name for p in out.iterdir() if p.name not in SLOT_FILES + ('slot.json',))
    if extra:
        raise ValueError('unexpected files in slot directory: %s' % extra)
    check_control_pins(out / 'root.img')
    return slot, raw


def build(image_dist, kernel_dist, tag, out, receipt, expect_commit=None, version=None):
    image_dist, kernel_dist, out, receipt = map(Path, (image_dist, kernel_dist, out, receipt))
    if out.exists() or receipt.exists():
        raise ValueError('slot output and receipt must be new')
    components, layout, kernel, release, commit, rootfs = inputs(image_dist, kernel_dist, tag, expect_commit)
    check_kernel(kernel_dist, kernel['profile'])
    version = slot_version(version, commit)
    run_build_slot(rootfs, layout['sha256'], kernel_dist, tag, out, version)
    slot, raw = verify_slot(out, tag, release, layout, commit, version)
    data = {
        'schema': 1, 'kind': 'lumenos-ab-slot-build', 'layout': LAYOUT, 'tag': tag, 'version': version,
        'image_flavor': components['image_flavor'], 'source_commit': commit,
        'rootfs': {'bytes': layout['bytes'], 'sha256': layout['sha256'],
                   'xz_bytes': rootfs.stat().st_size, 'xz_sha256': sha(rootfs)},
        'image_receipts': {name: record(image_dist / name) for name in ('build-components.json', 'rootfs-layout.json')},
        'kernel': {'profile': kernel['profile'], 'kernel_release': release,
                   'kernel_build': record(kernel_dist / 'kernel-build.json')},
        'slot_json': {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()},
        'files': slot['files'],
        'hardware_qualified': False,
    }
    with open(receipt, 'x') as stream:
        stream.write(json.dumps(data, indent=2, sort_keys=True) + '\n')
    return data


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('image-dist', 'kernel-dist', 'tag', 'out', 'receipt'):
        ap.add_argument('--' + name, required=True)
    ap.add_argument('--expect-commit')
    ap.add_argument('--version', help='OS release version (semver); default 0.0.0-dev.<commit12>')
    a = ap.parse_args(argv)
    try:
        data = build(a.image_dist, a.kernel_dist, a.tag, a.out, a.receipt, a.expect_commit, a.version)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print('release slot REFUSED: %s' % error, file=sys.stderr)
        return 1
    print(json.dumps({'slot_json_sha256': data['slot_json']['sha256'], 'kernel_release': data['kernel']['kernel_release'],
                      'rootfs_sha256': data['rootfs']['sha256'], 'tag': data['tag']}, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
