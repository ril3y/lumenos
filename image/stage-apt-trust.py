#!/usr/bin/env python3
"""Copy the image root's apt trust set into a directory of regular files.

The image build fetches packages with the builder's native apt pointed at the
image root (-o Dir=ROOT). Dir is a path prefix, not a chroot: an absolute
symlink such as ROOT/etc/apt/trusted.gpg.d/debian-archive-trixie.asc ->
/usr/share/keyrings/... would resolve on the builder and silently use the
builder's keyring bytes. This tool resolves every trust entry inside ROOT
(absolute link targets are re-rooted, links may not escape ROOT), copies the
resolved bytes into OUT/trusted.gpg.d as regular files, copies
ROOT/etc/apt/trusted.gpg if present, and refuses Signed-By in the sources
(the build writes its own sources without it). Native apt is then pointed at
OUT with Dir::Etc::TrustedParts / Dir::Etc::Trusted. A JSON record of every
staged file and its sha256 is printed for the build evidence.

usage: stage-apt-trust.py --root ROOT --out OUT
"""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

MAX_LINKS = 40
MAX_KEYRING_BYTES = 4 * 1024 * 1024
NAME = re.compile(r'[A-Za-z0-9_.+-]+')


def fail(message):
    raise SystemExit('apt trust staging refused: ' + message)


def resolve_in_root(root, path):
    """Resolve PATH (absolute, interpreted inside ROOT) with symlinks confined to ROOT."""
    parts = [p for p in path.split('/') if p]
    resolved = []
    links = 0
    while parts:
        part = parts.pop(0)
        if part == '.':
            continue
        if part == '..':
            if resolved:
                resolved.pop()
            continue
        candidate = root.joinpath(*resolved, part)
        if candidate.is_symlink():
            links += 1
            if links > MAX_LINKS:
                fail('too many symlinks under ' + path)
            target = os.readlink(candidate)
            if target.startswith('/'):
                resolved = []
            parts = [p for p in target.split('/') if p] + parts
            continue
        resolved.append(part)
    return root.joinpath(*resolved)


def read_keyring(root, inside):
    real = resolve_in_root(root, inside)
    try:
        st = real.lstat()
    except FileNotFoundError:
        fail('dangling trust entry %s (resolves to %s inside the root)' % (inside, real))
    if not real.is_file() or real.is_symlink():
        fail('trust entry %s is not a regular file inside the root' % inside)
    if st.st_size == 0 or st.st_size > MAX_KEYRING_BYTES:
        fail('trust entry %s has size %d' % (inside, st.st_size))
    return real.read_bytes(), '/' + str(real.relative_to(root))


def check_sources(root):
    for path in [root / 'etc/apt/sources.list', *sorted((root / 'etc/apt/sources.list.d').glob('*'))]:
        if path.is_file() and re.search(r'signed-by', path.read_text(errors='replace'), re.I):
            fail('%s uses Signed-By; the build writes sources without it' % path.relative_to(root))


def stage(root, out):
    root = root.resolve()
    if not (root / 'etc/apt').is_dir():
        fail('no etc/apt under ' + str(root))
    check_sources(root)
    parts_out = out / 'trusted.gpg.d'
    if out.exists() and any(out.iterdir()):
        fail('output directory must be empty: ' + str(out))
    parts_out.mkdir(parents=True, exist_ok=True)
    record = {'schema': 1, 'trusted_parts': [], 'trusted': None}
    parts_in = root / 'etc/apt/trusted.gpg.d'
    names = sorted(os.listdir(parts_in)) if parts_in.is_dir() else []
    for name in names:
        if not NAME.fullmatch(name):
            fail('unexpected trust entry name %r' % name)
        if not (name.endswith('.gpg') or name.endswith('.asc')):
            continue  # apt ignores other names in trusted.gpg.d
        data, source = read_keyring(root, '/etc/apt/trusted.gpg.d/' + name)
        (parts_out / name).write_bytes(data)
        record['trusted_parts'].append({'name': name, 'resolved_in_root': source,
                                        'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    trusted = out / 'trusted.gpg'
    if (root / 'etc/apt/trusted.gpg').exists() or (root / 'etc/apt/trusted.gpg').is_symlink():
        data, source = read_keyring(root, '/etc/apt/trusted.gpg')
        trusted.write_bytes(data)
        record['trusted'] = {'resolved_in_root': source, 'bytes': len(data),
                             'sha256': hashlib.sha256(data).hexdigest()}
    if not record['trusted_parts'] and record['trusted'] is None:
        fail('the root has no apt trust anchors')
    return record


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--root', required=True, type=Path)
    ap.add_argument('--out', required=True, type=Path)
    a = ap.parse_args(argv)
    json.dump(stage(a.root, a.out), sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
