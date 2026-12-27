#!/usr/bin/env python3
"""The ab-1 host-tool closure: the exact files an installer executes to prepare a unit's A/B userdata volume.

package-system.py copies this closure into the release archive under tools/ab-1/ (beside the slot set under
image/ab-slot/), so the archive's release-manifest.json authenticates every byte. Files keep their repository
paths inside tools/ab-1/ because prepare-userdata.py resolves its siblings relative to itself. closure.json is
informational inventory (entry point, receipt schema, host requirements, per-file sha256); the installer's
authority remains the authenticated archive and its own descriptor.

  host-tools.py build OUT      write OUT/ (must not exist) with the files and closure.json
  host-tools.py verify DIR     check DIR against its closure.json (exact file set and hashes)
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys

REPO = Path(__file__).resolve().parents[2]
ENTRY = 'image/ab/prepare-userdata.py'
FILES = (
    ENTRY,
    'image/ab/make-boot-script.py',     # boot.scr generator (imported by the entry)
    'image/ab/mke2fs.conf',             # pinned ext4 creation profile (U-Boot 2020.04 verified)
    'image/ab/initramfs/init.c',        # the PERSIST list the entry cross-checks
    'services/lumenos-ab/lumenos-abctl',  # control-block model (imported by the entry)
)
HOST = {
    'python': '>=3.11, standard library only (tested 3.13)',
    'e2fsprogs': {'binaries': ['/usr/sbin/mkfs.ext4', '/usr/sbin/e2fsck', '/usr/sbin/debugfs', '/usr/sbin/dumpe2fs'],
                  'tested': '1.47.2',
                  'note': 'any version that creates exactly the pinned feature set; the entry refuses otherwise'},
    'privilege': 'root, or fakeroot on PATH (files must be owned 0:0 inside the volume)',
    'devices': 'none: the tool never opens a device; the installer writes receipt write_extents itself',
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def receipt_schema():
    spec = importlib.util.spec_from_file_location('ab_prepare', REPO / ENTRY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {'layout': module.LAYOUT, 'tool': module.TOOL, 'schema': module.SCHEMA}


def build(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    files = {}
    for name in FILES:
        src = REPO / name
        if src.is_symlink() or not src.is_file():
            raise ValueError('closure input is not a regular file: ' + name)
        dest = out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        dest.chmod(0o755 if name in (ENTRY, 'image/ab/make-boot-script.py', 'services/lumenos-ab/lumenos-abctl')
                   else 0o644)
        files[name] = sha256(dest)
        if files[name] != sha256(src):
            raise ValueError('closure copy changed while copying: ' + name)
    closure = {'schema': 1, 'layout': 'ab-1', 'entry': ENTRY, 'receipt': receipt_schema(), 'files': files,
               'host': HOST, 'authority': 'informational: tools/ab-1/ is authenticated by the release archive '
                                          'and its release-manifest.json, never by this file'}
    (out / 'closure.json').write_text(json.dumps(closure, sort_keys=True, indent=2) + '\n')
    return closure


def verify(directory):
    directory = Path(directory)
    closure = json.loads((directory / 'closure.json').read_text())
    if closure.get('schema') != 1 or closure.get('layout') != 'ab-1' or closure.get('entry') != ENTRY:
        raise ValueError('closure.json identity differs')
    present = {str(p.relative_to(directory)) for p in directory.rglob('*') if p.is_file() or p.is_symlink()}
    if present != set(closure['files']) | {'closure.json'}:
        raise ValueError('closure file set differs: %s' % sorted(present ^ (set(closure['files']) | {'closure.json'})))
    for name, digest in closure['files'].items():
        path = directory / name
        if path.is_symlink() or not path.is_file() or sha256(path) != digest:
            raise ValueError('closure file differs: ' + name)
    return closure


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('build').add_argument('out', type=Path)
    sub.add_parser('verify').add_argument('dir', type=Path)
    args = parser.parse_args(argv)
    try:
        result = build(args.out) if args.command == 'build' else verify(args.dir)
    except (OSError, ValueError, KeyError) as error:
        print('host-tools: refused: %s' % error, file=sys.stderr)
        return 2
    print(json.dumps({'files': len(result['files']), 'entry': result['entry']}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
