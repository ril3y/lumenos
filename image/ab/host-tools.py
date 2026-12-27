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
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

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
    'commands': {'always': ['chown'],
                 'not_root': ['fakeroot', 'sh'],
                 'note': 'chown -R 0:0 on the staging tree; as non-root it runs as `fakeroot sh -ec ...`'},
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


def inventory(directory):
    """Every entry under DIRECTORY by lstat (never following links): regular files by relative
    path, directories by relative path; any other kind (link, FIFO, socket, device) is refused."""
    files, dirs = {}, set()
    for root, subdirs, names in os.walk(directory, followlinks=False):
        for name in subdirs + names:
            path = Path(root) / name
            rel = str(path.relative_to(directory))
            mode = os.lstat(path).st_mode
            if stat.S_ISDIR(mode):
                dirs.add(rel)
            elif stat.S_ISREG(mode):
                files[rel] = path
            else:
                raise ValueError('closure holds a non-regular entry: ' + rel)
    return files, dirs


def expected_dirs(names):
    return {str(parent) for name in names for parent in Path(name).parents if str(parent) != '.'}


def verify(directory):
    """DIRECTORY holds exactly the closure.json inventory: no other file, directory or entry."""
    directory = Path(directory)
    files, dirs = inventory(directory)
    if 'closure.json' not in files:
        raise ValueError('closure file set differs: closure.json missing')
    closure = json.loads(files['closure.json'].read_text())
    if closure.get('schema') != 1 or closure.get('layout') != 'ab-1' or closure.get('entry') != ENTRY:
        raise ValueError('closure.json identity differs')
    want = set(closure['files']) | {'closure.json'}
    if set(files) != want:
        raise ValueError('closure file set differs: %s' % sorted(set(files) ^ want))
    if dirs != expected_dirs(want):
        raise ValueError('closure directory set differs: %s' % sorted(dirs ^ expected_dirs(want)))
    for name, digest in closure['files'].items():
        if sha256(files[name]) != digest:
            raise ValueError('closure file differs: ' + name)
    return closure


def expected_inventory():
    """{path under tools/ab-1: sha256} that THIS source tree's closure must be, closure.json
    included (built canonically from the reviewed files, so a regenerated closure.json naming
    other bytes cannot match)."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'ab-1'
        build(out)
        files, _ = inventory(out)
        return {name: sha256(path) for name, path in files.items()}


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
