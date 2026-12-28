#!/usr/bin/env python3
"""Write the release statement for a candidate (make-candidate.py output), ready to sign.

    make-release-statement.py --candidate CANDIDATE_DIR --version 0.6.0 --out release-statement.json
    ssh-keygen -Y sign -f KEY -n lumenos-release release-statement.json   # -> .sig

The statement is the one file an installer needs to decide whether a downloaded release is
the one its publisher signed. It names the release (repository, tag, version, asset) and
binds, by exact bytes and sha256:
- the installer archive and its release-manifest.json (which pins every archive member);
- the candidate descriptor (embedded, so no second fetch is needed);
- for layout ab-1: slot.json, the slot build receipt, each slot file, and the host-tool
  protocol (sha256 of tools/ab-1/closure.json). The installer runs host tools only from its
  own reviewed, bundled set for that protocol; the statement never supplies tool code.

Every value is re-derived here from the candidate's own bytes: the archive is hashed as a
stream, release-manifest.json, the slot receipt, slot.json and closure.json are read from
the archive, and the flat ab-slot/ copies must equal their archive members. Any mismatch
refuses and writes nothing. This script never signs and never publishes; see
docs/release-trust.md for signing, verifying, rotating keys and using your own key.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tarfile

KIND = 'lumenos-release-statement'
NAMESPACE = 'lumenos-release'
SLOT_FILES = ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')
VERSION = re.compile(r'^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-[0-9A-Za-z.]+)?$')
HEX = re.compile(r'^[0-9a-f]{64}$')
LIMIT = 4 * 1024 * 1024     # metadata members are small; refuse anything larger


class Refused(Exception):
    pass


def need(ok, why):
    if not ok:
        raise Refused(why)


def digest(data):
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def file_digest(path):
    h, n = hashlib.sha256(), 0
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 22), b''):
            h.update(chunk)
            n += len(chunk)
    return {'bytes': n, 'sha256': h.hexdigest()}


def read_json(path):
    need(path.is_file() and not path.is_symlink(), '%s is not a regular file' % path.name)
    need(path.stat().st_size <= LIMIT, '%s is too large' % path.name)
    return path.read_bytes(), json.loads(path.read_bytes())


def archive_members(path, wanted):
    """{name: bytes} for the wanted members, named as in release-manifest.json."""
    found = {}
    with tarfile.open(path, 'r:') as tar:
        for member in tar:
            rel = member.name[2:] if member.name.startswith('./') else member.name
            if rel not in wanted:
                continue
            need(member.isfile(), 'archive member %s is not a regular file' % rel)
            need(rel not in found, 'archive has %s twice' % rel)
            need(member.size <= wanted[rel], 'archive member %s is too large' % rel)
            found[rel] = tar.extractfile(member).read()
    missing = sorted(set(wanted) - set(found))
    need(not missing, 'archive lacks %s' % ', '.join(missing))
    return found


def build(candidate, version):
    candidate = Path(candidate)
    need(VERSION.fullmatch(version or ''), 'version must be MAJOR.MINOR.PATCH[-PRERELEASE]')
    desc_raw, desc = read_json(candidate / 'candidate-descriptor.json')
    github = desc.get('github') or {}
    tag, asset, repo = github.get('tag'), github.get('asset'), github.get('repository')
    need(isinstance(tag, str) and isinstance(asset, str) and isinstance(repo, str),
         'candidate descriptor names no repository/tag/asset')
    need(re.fullmatch(r'[A-Za-z0-9._-]+\.tar', asset) is not None, 'unsafe asset name %r' % asset)
    archive = candidate / asset
    need(archive.is_file() and not archive.is_symlink(), 'archive %s missing' % asset)
    whole = file_digest(archive)
    need(whole == desc.get('archive'), 'archive bytes differ from the candidate descriptor')

    slot_root = 'image/ab-slot/'
    wanted = {'release-manifest.json': LIMIT, 'image/ab-slot-build.json': LIMIT,
              slot_root + 'slot.json': LIMIT, 'tools/ab-1/closure.json': LIMIT}
    members = archive_members(archive, wanted)
    manifest_raw = members['release-manifest.json']
    need(hashlib.sha256(manifest_raw).hexdigest() == desc.get('release_manifest_sha256'),
         'release-manifest.json differs from the candidate descriptor')
    manifest = json.loads(manifest_raw)
    files = manifest.get('files') or {}
    for rel in ('image/ab-slot-build.json', slot_root + 'slot.json', 'tools/ab-1/closure.json'):
        need(files.get(rel) == hashlib.sha256(members[rel]).hexdigest(),
             '%s differs from release-manifest.json' % rel)

    slot_raw = members[slot_root + 'slot.json']
    slot = json.loads(slot_raw)
    need(slot.get('layout') == 'ab-1', 'slot layout is not ab-1')
    need(sorted(slot.get('files') or {}) == sorted(SLOT_FILES), 'slot.json lists other files')
    need(slot.get('tag') == tag, 'slot tag %r is not the release tag %r' % (slot.get('tag'), tag))
    need(slot.get('version') == version, 'slot version %r is not %r' % (slot.get('version'), version))
    need(slot.get('source_commit') == desc.get('source_commit'), 'slot and image source commits differ')
    slot_files = {}
    for name in SLOT_FILES:
        rec = slot['files'][name]
        need(files.get(slot_root + name) == rec.get('sha256'),
             '%s differs between slot.json and release-manifest.json' % name)
        flat = candidate / 'ab-slot' / name
        need(file_digest(flat) == {'bytes': rec.get('bytes'), 'sha256': rec.get('sha256')},
             'flat copy ab-slot/%s differs from slot.json' % name)
        slot_files[name] = {'bytes': rec['bytes'], 'sha256': rec['sha256']}
    flat_slot = candidate / 'ab-slot' / 'slot.json'
    need(flat_slot.read_bytes() == slot_raw, 'flat ab-slot/slot.json differs from the archive member')

    statement = {
        'schema': 1,
        'kind': KIND,
        'namespace': NAMESPACE,
        'repository': repo,
        'tag': tag,
        'version': version,
        'asset': asset,
        'archive': whole,
        'release_manifest_sha256': desc['release_manifest_sha256'],
        'candidate_descriptor_sha256': hashlib.sha256(desc_raw).hexdigest(),
        'candidate_descriptor': desc,
        'source_commit': desc['source_commit'],
        'kernel_release': slot.get('kernel_release'),
        'hardware_qualified': bool(desc.get('hardware_qualified')),
        'ab1': {
            'layout': 'ab-1',
            'tool_protocol': hashlib.sha256(members['tools/ab-1/closure.json']).hexdigest(),
            'slot_json': digest(slot_raw),
            'slot_build': digest(members['image/ab-slot-build.json']),
            'slot_files': slot_files,
        },
    }
    for value in (statement['release_manifest_sha256'], statement['source_commit']):
        need(isinstance(value, str) and (HEX.fullmatch(value) or re.fullmatch(r'[0-9a-f]{40}', value)),
             'bad hash or commit %r' % value)
    need(statement['hardware_qualified'] is False, 'candidate claims hardware qualification')
    return statement


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--candidate', required=True)
    ap.add_argument('--version', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args(argv)
    out = Path(a.out)
    try:
        need(not os.path.lexists(out), '%s exists' % out)
        statement = build(a.candidate, a.version)
    except (Refused, ValueError, KeyError, OSError, tarfile.TarError) as e:
        print('refused: %s' % e, file=sys.stderr)
        return 1
    data = (json.dumps(statement, indent=2, sort_keys=True) + '\n').encode()
    with open(out, 'xb') as f:
        f.write(data)
    print(json.dumps({'statement': str(out), 'sha256': hashlib.sha256(data).hexdigest(),
                      'tag': statement['tag'], 'version': statement['version'],
                      'sign': 'ssh-keygen -Y sign -f KEY -n %s %s' % (NAMESPACE, out)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
