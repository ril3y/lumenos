#!/usr/bin/env python3
"""Write the release statement for a candidate (make-candidate.py output), ready to sign.

    make-release-statement.py --candidate CANDIDATE_DIR --version 0.6.0 --out release-statement.json
    ssh-keygen -Y sign -f KEY -n lumenos-release release-statement.json   # -> .sig

The statement is the one file an installer needs to decide whether a downloaded release is
the one its publisher signed. It names the release (repository, tag, version, asset) and
binds, by exact bytes and sha256:
- the installer archive and its release-manifest.json (which pins every archive member);
- the candidate descriptor, embedded; its bytes must be canonical (sorted keys, two-space
  indent, ASCII, trailing newline), so a verifier re-serialises the embedded object that way
  and must get candidate_descriptor_sha256;
- for layout ab-1: slot.json, the slot build receipt, each slot file, and the host-tool
  protocol (sha256 of tools/ab-1/closure.json). The installer runs host tools only from its
  own reviewed, bundled set for that protocol; the statement never supplies tool code.

Everything is re-derived from the candidate's own bytes before anything is written:
- the archive file is hashed whole and must equal the descriptor;
- every archive member is stream-hashed: names must be safe, unique, regular files, and the
  inventory must be exactly release-manifest.json's files plus release-manifest.json and
  SHA256SUMS, each with its manifest hash; every SHA256SUMS line must match too;
- JSON is parsed strictly (duplicate keys, NaN and wrong types refuse);
- slot.json, the slot build receipt, the descriptor and the flat ab-slot/ copies must agree
  on files, source commit, tag, version, kernel and rootfs.
Any disagreement refuses and writes nothing. This script never signs and never publishes;
see docs/release-trust.md for signing, verifying, rotating keys and using your own key.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tarfile

KIND = 'lumenos-release-statement'
NAMESPACE = 'lumenos-release'
SLOT_FILES = ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')
SLOT_DIR = 'image/ab-slot/'
RECEIPT = 'image/ab-slot-build.json'
CLOSURE = 'tools/ab-1/closure.json'
EXTRA = ('release-manifest.json', 'SHA256SUMS')    # archive members the manifest cannot list
SLOT_RECEIPTS = ('build-components.json', 'rootfs-layout.json')   # build-release-slot.py records


def _candidate_module():
    """make-candidate.py, the writer of the descriptor: its receipt names and scope are the schema."""
    spec = importlib.util.spec_from_file_location('make_candidate', Path(__file__).with_name('make-candidate.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MC = _candidate_module()
DESCRIPTOR_RECEIPTS = tuple(_MC.RECEIPTS)
DESCRIPTOR_SCOPE = _MC.SCOPE
DESCRIPTOR_KEYS = {'schema', 'kind', 'github', 'archive', 'release_manifest_sha256', 'rootfs', 'boot',
                   'kernel_release', 'source_commit', 'parent_rootfs_sha256', 'receipts',
                   'hardware_qualified', 'scope'}
VERSION = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z.]+)?')
HEX64 = re.compile(r'[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')
NAME = re.compile(r'[A-Za-z0-9._-]+')
META_LIMIT = 4 * 1024 * 1024        # metadata members kept in memory
MAX_MEMBERS = 4098


class Refused(Exception):
    pass


def need(ok, why):
    if not ok:
        raise Refused(why)


def strict_json(raw, what):
    def pairs(items):
        keys = [k for k, _ in items]
        need(len(keys) == len(set(keys)), '%s has a duplicate key' % what)
        return dict(items)

    def constant(token):
        raise Refused('%s has %s' % (what, token))
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise Refused('%s is not JSON: %s' % (what, e))
    need(isinstance(value, dict), '%s is not an object' % what)
    return value


def canonical(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + '\n').encode()


def is_int(v):
    return type(v) is int and v >= 0


def is_digest(v):
    return (isinstance(v, dict) and set(v) == {'bytes', 'sha256'} and is_int(v['bytes'])
            and isinstance(v['sha256'], str) and HEX64.fullmatch(v['sha256']) is not None)


def digest(data):
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def file_digest(path):
    h, n = hashlib.sha256(), 0
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 22), b''):
            h.update(chunk)
            n += len(chunk)
    return {'bytes': n, 'sha256': h.hexdigest()}


def safe_name(name):
    return (isinstance(name, str) and name != '' and not name.startswith('/') and '\\' not in name
            and all(p not in ('', '.', '..') for p in name.split('/')))


def read_archive(path, keep):
    """Stream every member once: {name: digest}, plus the bytes of the members in keep."""
    seen, kept = {}, {}
    with tarfile.open(path, 'r:') as tar:
        for member in tar:
            need(len(seen) < MAX_MEMBERS, 'archive has too many members')
            name = member.name
            need(safe_name(name), 'unsafe archive member name %r' % name)
            need(name not in seen, 'archive has %s twice' % name)
            need(member.isreg(), 'archive member %s is not a regular file' % name)
            src = tar.extractfile(member)
            h, n, buf = hashlib.sha256(), 0, []
            for chunk in iter(lambda: src.read(1 << 22), b''):
                h.update(chunk)
                n += len(chunk)
                if name in keep:
                    need(n <= META_LIMIT, 'archive member %s is too large' % name)
                    buf.append(chunk)
            need(n == member.size, 'archive member %s is truncated' % name)
            seen[name] = {'bytes': n, 'sha256': h.hexdigest()}
            if name in keep:
                kept[name] = b''.join(buf)
    missing = sorted(set(keep) - set(kept))
    need(not missing, 'archive lacks %s' % ', '.join(missing))
    return seen, kept


def check_inventory(seen, manifest, sums_raw):
    files = manifest.get('files')
    need(isinstance(files, dict) and files, 'release-manifest.json has no files')
    for name, sha in files.items():
        need(safe_name(name) and name not in EXTRA, 'manifest names unsafe path %r' % name)
        need(isinstance(sha, str) and HEX64.fullmatch(sha) is not None,
             'manifest hash for %s is malformed' % name)
    need(set(seen) == set(files) | set(EXTRA),
         'archive inventory differs from release-manifest.json: extra %s, missing %s'
         % (sorted(set(seen) - set(files) - set(EXTRA))[:5], sorted(set(files) - set(seen))[:5]))
    for name, sha in files.items():
        need(seen[name]['sha256'] == sha, '%s differs from release-manifest.json' % name)
    try:
        lines = sums_raw.decode('ascii').splitlines()
    except UnicodeDecodeError:
        raise Refused('SHA256SUMS is not ASCII')
    listed = set()
    for line in lines:
        m = re.fullmatch(r'([0-9a-f]{64})  (.+)', line)
        need(m is not None, 'SHA256SUMS has a malformed line')
        sha, name = m.groups()
        need(name in seen and name != 'SHA256SUMS' and name not in listed,
             'SHA256SUMS lists %r, which the archive does not hold once' % name)
        need(seen[name]['sha256'] == sha, '%s differs from SHA256SUMS' % name)
        listed.add(name)
    need('release-manifest.json' in listed, 'SHA256SUMS does not cover release-manifest.json')


def check_descriptor(desc):
    """The exact schema make-candidate.py writes; any other key, type or value refuses."""
    schema = desc.get('schema')
    need(type(schema) is int and schema in (1, 2), 'candidate descriptor schema is unsupported')
    keys = DESCRIPTOR_KEYS | ({'ab_slot_source'} if schema == 2 else set())
    need(set(desc) == keys, 'candidate descriptor keys differ: extra %s, missing %s'
         % (sorted(set(desc) - keys), sorted(keys - set(desc))))
    if schema == 2:
        try:
            _MC.FMT.check_source(desc['ab_slot_source'])
        except ValueError as error:
            raise Refused(str(error)) from error
    need(desc['kind'] == 'lumenos-generic-image-candidate', 'not a generic image candidate')
    need(desc['hardware_qualified'] is False, 'candidate descriptor hardware_qualified is not false')
    need(desc['parent_rootfs_sha256'] is None, 'candidate descriptor names a parent rootfs')
    need(desc['scope'] == DESCRIPTOR_SCOPE, 'candidate descriptor scope differs')
    need(is_digest(desc['archive']), 'candidate descriptor archive is malformed')
    need(is_digest(desc['boot']), 'candidate descriptor boot is malformed')
    need(isinstance(desc['release_manifest_sha256'], str)
         and HEX64.fullmatch(desc['release_manifest_sha256']) is not None, 'manifest pin is malformed')
    need(isinstance(desc['source_commit'], str) and COMMIT.fullmatch(desc['source_commit']) is not None,
         'source commit is malformed')
    need(isinstance(desc['kernel_release'], str)
         and re.fullmatch(r'[0-9][0-9A-Za-z.+_-]{0,127}', desc['kernel_release']) is not None
         and not desc['kernel_release'].endswith('-ab1'), 'candidate kernel_release is malformed')
    gh = desc['github']
    need(isinstance(gh, dict) and set(gh) == {'repository', 'tag', 'asset', 'published'}
         and all(isinstance(gh[k], str) for k in ('repository', 'tag', 'asset'))
         and gh['published'] is False, 'candidate descriptor github block is malformed')
    need(re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9._-]+', gh['repository']) is not None, 'bad repository')
    need(NAME.fullmatch(gh['tag']) is not None, 'bad tag')
    need(NAME.fullmatch(gh['asset']) is not None and gh['asset'].endswith('.tar'), 'bad asset name')
    if schema == 2:
        need(gh['asset'] == 'lumenos-mirror-'+gh['tag']+'.tar' and len(gh['asset']) <= 150, 'format-2 archive basename differs from tag')
    rootfs = desc['rootfs']
    need(isinstance(rootfs, dict) and set(rootfs) == {'bytes', 'sha256', 'xz_bytes', 'xz_sha256'}
         and is_int(rootfs['bytes']) and is_int(rootfs['xz_bytes'])
         and all(isinstance(rootfs[k], str) and HEX64.fullmatch(rootfs[k]) is not None
                 for k in ('sha256', 'xz_sha256')), 'candidate descriptor rootfs is malformed')
    receipts = desc['receipts']
    need(isinstance(receipts, dict) and set(receipts) == set(DESCRIPTOR_RECEIPTS)
         and all(is_digest(v) for v in receipts.values()), 'candidate descriptor receipts are malformed')


def check_descriptor_members(desc, seen, manifest):
    """The descriptor's boot image, compressed rootfs and receipts are the archived files."""
    need(seen.get('image/mirror-boot.img') == desc['boot'], 'boot image differs from the descriptor')
    need(seen.get('image/mirror-rootfs.img.xz')
         == {'bytes': desc['rootfs']['xz_bytes'], 'sha256': desc['rootfs']['xz_sha256']},
         'compressed rootfs differs from the descriptor')
    for name, row in desc['receipts'].items():
        need(seen.get('image/' + name) == row, 'receipt %s differs from the archive' % name)
    need(manifest.get('kernelrelease') == desc['kernel_release'],
         'release manifest kernel differs from the descriptor')


def check_slot(slot, tag, version, commit, base_kernel):
    need(type(slot.get('schema')) is int and slot['schema'] == 1, 'slot.json schema is not 1')
    need(slot.get('layout') == 'ab-1', 'slot layout is not ab-1')
    files = slot.get('files')
    need(isinstance(files, dict) and sorted(files) == sorted(SLOT_FILES), 'slot.json lists other files')
    need(all(is_digest(files[n]) for n in SLOT_FILES), 'slot.json file rows are malformed')
    need(slot.get('tag') == tag, 'slot tag %r is not the release tag %r' % (slot.get('tag'), tag))
    need(slot.get('version') == version, 'slot version %r is not %r' % (slot.get('version'), version))
    need(slot.get('source_commit') == commit, 'slot and image source commits differ')
    kver = slot.get('kernel_release')
    need(kver == base_kernel + '-ab1', 'slot kernel %r is not the image kernel %r + -ab1' % (kver, base_kernel))
    return kver


def check_receipt(receipt, slot, slot_raw, desc, seen, tag, version, kver):
    need(type(receipt.get('schema')) is int and receipt['schema'] == 1, 'slot receipt schema is not 1')
    need(receipt.get('kind') == 'lumenos-ab-slot-build' and receipt.get('layout') == 'ab-1',
         'slot receipt is not an ab-1 slot build')
    need(receipt.get('hardware_qualified') is False, 'slot receipt hardware_qualified is not false')
    need(receipt.get('image_flavor') == 'release', 'slot receipt is not from a release image')
    need((receipt.get('source_commit'), receipt.get('tag'), receipt.get('version'))
         == (desc['source_commit'], tag, version), 'slot receipt names another commit/tag/version')
    kernel = receipt.get('kernel')
    need(isinstance(kernel, dict) and kernel.get('kernel_release') == kver,
         'slot receipt kernel differs from slot.json')
    need(receipt.get('slot_json') == digest(slot_raw), 'slot receipt names another slot.json')
    need(receipt.get('files') == slot['files'], 'slot receipt files differ from slot.json')
    rootfs = receipt.get('rootfs')
    need(rootfs == desc['rootfs'],
         'slot was not built from this image rootfs')
    image_receipts = receipt.get('image_receipts')
    need(isinstance(image_receipts, dict) and set(image_receipts) == set(SLOT_RECEIPTS),
         'slot receipt image receipts are not exactly %s' % ', '.join(SLOT_RECEIPTS))
    for name, row in image_receipts.items():
        need(row == desc['receipts'].get(name), 'slot receipt %s differs from the descriptor' % name)
        need(seen.get('image/' + name) == row, 'slot receipt %s differs from the archive' % name)


def build(candidate, version):
    candidate = Path(candidate)
    need(isinstance(version, str) and VERSION.fullmatch(version) is not None,
         'version must be MAJOR.MINOR.PATCH[-PRERELEASE]')
    desc_path = candidate / 'candidate-descriptor.json'
    need(desc_path.is_file() and not desc_path.is_symlink() and desc_path.stat().st_size <= META_LIMIT,
         'candidate-descriptor.json missing or not a small regular file')
    desc_raw = desc_path.read_bytes()
    desc = strict_json(desc_raw, 'candidate-descriptor.json')
    need(desc_raw == canonical(desc), 'candidate-descriptor.json is not canonical JSON')
    check_descriptor(desc)
    tag, asset = desc['github']['tag'], desc['github']['asset']

    archive = candidate / asset
    need(archive.is_file() and not archive.is_symlink(), 'archive %s missing' % asset)
    need(file_digest(archive) == desc['archive'], 'archive bytes differ from the candidate descriptor')
    external_format = desc['schema'] == 2
    keep = {'release-manifest.json', 'SHA256SUMS', RECEIPT, CLOSURE,
            _MC.FMT.EXTERNAL if external_format else SLOT_DIR + 'slot.json'}
    seen, kept = read_archive(archive, keep)
    manifest_raw = kept['release-manifest.json']
    need(hashlib.sha256(manifest_raw).hexdigest() == desc['release_manifest_sha256'],
         'release-manifest.json differs from the candidate descriptor')
    manifest = strict_json(manifest_raw, 'release-manifest.json')
    need(manifest.get('hardware_qualified') is False and manifest.get('per_unit_firmware_shipped') is False,
         'release manifest is not a generic unqualified release')
    if external_format:
        try:
            _MC.FMT.check_manifest(manifest)
        except ValueError as error:
            raise Refused(str(error)) from error
    check_inventory(seen, manifest, kept['SHA256SUMS'])
    check_descriptor_members(desc, seen, manifest)

    external = None
    if external_format:
        try:
            external_raw = kept[_MC.FMT.EXTERNAL]
            external = _MC.FMT.check_external(external_raw)
            need(desc['ab_slot_source'] == {'kind': 'external-ab-slot', 'member': _MC.FMT.EXTERNAL, **digest(external_raw)}, 'external metadata differs from descriptor')
            need(external['release'] == {'repository': desc['github']['repository'], 'tag': tag, 'version': version,
                 'source_commit': desc['source_commit'], 'kernel_release': desc['kernel_release']+'-ab1'}, 'external metadata names another release')
            need(external['slot_build'] == {'member': RECEIPT, **seen[RECEIPT]}, 'external receipt pin differs')
            need(not (candidate/'ab-slot').is_symlink(), 'flat slot directory is a symlink')
            for name in _MC.FMT.FILES:
                need(_MC.FMT.file_pin(candidate/'ab-slot'/name, _MC.FMT.SLOT_MAX if name == 'slot.json' else _MC.FMT.PAYLOAD_MAX) == external['slot_files'][name], 'external flat file differs: '+name)
            slot_raw = _MC.FMT.read_small(candidate/'ab-slot/slot.json', _MC.FMT.SLOT_MAX)
            need(digest(slot_raw) == external['slot_files']['slot.json'], 'external slot.json bytes changed after pinning')
        except ValueError as error:
            raise Refused(str(error)) from error
    else:
        need(type(manifest.get('schema')) is int and manifest['schema'] == 1 and _MC.FMT.EXTERNAL not in seen, 'mixed installer format')
        slot_raw = kept[SLOT_DIR + 'slot.json']
    slot = strict_json(slot_raw, 'slot.json')
    kver = check_slot(slot, tag, version, desc['source_commit'], desc['kernel_release'])
    for name in SLOT_FILES:
        source_pin = external['slot_files'][name] if external_format else seen[SLOT_DIR + name]
        need(source_pin == slot['files'][name], 'authenticated %s differs from slot.json' % name)
        flat = candidate / 'ab-slot' / name
        need(flat.is_file() and not flat.is_symlink() and file_digest(flat) == slot['files'][name],
             'flat copy ab-slot/%s differs from slot.json' % name)
    need((candidate / 'ab-slot' / 'slot.json').read_bytes() == slot_raw,
         'flat ab-slot/slot.json differs from the archive member')
    receipt_raw = kept[RECEIPT]
    check_receipt(strict_json(receipt_raw, 'slot receipt'), slot, slot_raw, desc, seen, tag, version, kver)
    strict_json(kept[CLOSURE], 'tools/ab-1/closure.json')

    return {
        'schema': desc['schema'],
        'kind': KIND,
        'namespace': NAMESPACE,
        'repository': desc['github']['repository'],
        'tag': tag,
        'version': version,
        'asset': asset,
        'archive': desc['archive'],
        'release_manifest_sha256': desc['release_manifest_sha256'],
        'candidate_descriptor_sha256': hashlib.sha256(desc_raw).hexdigest(),
        'candidate_descriptor': desc,
        'source_commit': desc['source_commit'],
        'kernel_release': kver,
        'hardware_qualified': False,
        'ab1': {
            'layout': 'ab-1',
            'tool_protocol': seen[CLOSURE]['sha256'],
            'slot_json': digest(slot_raw),
            'slot_build': digest(receipt_raw),
            'slot_files': {n: dict(slot['files'][n]) for n in SLOT_FILES},
        },
    }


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
    except (Refused, OSError, tarfile.TarError) as e:
        print('refused: %s' % e, file=sys.stderr)
        return 1
    data = canonical(statement)
    with open(out, 'xb') as f:
        f.write(data)
    print(json.dumps({'statement': str(out), 'sha256': hashlib.sha256(data).hexdigest(),
                      'tag': statement['tag'], 'version': statement['version'],
                      'sign': 'ssh-keygen -Y sign -f KEY -n %s %s' % (NAMESPACE, out)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
