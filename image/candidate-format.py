#!/usr/bin/env python3
"""Data-only format-2 producer contract. No installer dispatch or publication authority."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

EXTERNAL = 'image/external-ab-slot.json'
RECEIPT = 'image/ab-slot-build.json'
FILES = ('slot.json', 'Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')
META_MAX = 64 * 1024
SLOT_MAX = 1024 * 1024
PAYLOAD_MAX = 4 * 1024**3
REPOSITORY = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}')
TAG = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')
VERSION = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z.]+)?')
HEX = re.compile('[0-9a-f]{64}')


def canonical(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + '\n').encode()


def strict(raw):
    def pairs(rows):
        obj = {}
        for key, value in rows:
            if key in obj:
                raise ValueError('duplicate JSON field: ' + key)
            obj[key] = value
        return obj
    def constant(value):
        raise ValueError('nonfinite JSON: ' + value)
    try:
        result = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError('invalid format-2 JSON') from error
    if not isinstance(result, dict):
        raise ValueError('format-2 metadata is not an object')
    return result


def pin(raw):
    return {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}


def check_pin(row, limit=PAYLOAD_MAX):
    if (not isinstance(row, dict) or set(row) != {'bytes', 'sha256'}
            or type(row['bytes']) is not int or not 0 < row['bytes'] <= limit
            or not isinstance(row['sha256'], str) or not HEX.fullmatch(row['sha256'])):
        raise ValueError('invalid external file pin')
    return row


def file_pin(path, limit=None):
    path = Path(path)
    if path.is_symlink():
        raise ValueError('format-2 file symlink: ' + path.name)
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError('format-2 file is not a singly-linked regular file')
        if limit is not None and not 0 < before.st_size <= limit:
            raise ValueError('format-2 file exceeds bound')
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
        after = os.fstat(source.fileno())
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError('format-2 input changed while hashing')
    return {'bytes': before.st_size, 'sha256': digest}


def read_small(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit:
            raise ValueError('format-2 metadata is not a bounded regular file')
        raw = source.read(limit+1)
    if not 0 < len(raw) <= limit:
        raise ValueError('format-2 metadata exceeds bound')
    return raw


def identity(repository, tag, slot):
    if (not isinstance(repository, str) or not REPOSITORY.fullmatch(repository)
            or not isinstance(tag, str) or not TAG.fullmatch(tag) or tag.lower() == 'latest'
            or len('lumenos-mirror-' + tag + '.tar') > 150):
        raise ValueError('fixed repository/tag and archive basename required')
    version, commit, kernel = slot.get('version'), slot.get('source_commit'), slot.get('kernel_release')
    if (not isinstance(version, str) or not VERSION.fullmatch(version)
            or not isinstance(commit, str) or not re.fullmatch('[0-9a-f]{40}', commit)
            or not isinstance(kernel, str) or not re.fullmatch(r'[0-9][0-9A-Za-z.+_-]{0,127}', kernel)
            or not kernel.endswith('-ab1') or slot.get('tag') != tag):
        raise ValueError('external slot release identity invalid')
    return dict(repository=repository, tag=tag, version=version, source_commit=commit, kernel_release=kernel)


def check_external(raw):
    if not 0 < len(raw) <= META_MAX:
        raise ValueError('external metadata exceeds bound')
    obj = strict(raw)
    if (set(obj) != {'schema', 'kind', 'layout', 'release', 'slot_files', 'slot_build'}
            or type(obj['schema']) is not int or obj['schema'] != 1
            or obj['kind'] != 'lumenos-external-ab-slot' or obj['layout'] != 'ab-1'):
        raise ValueError('external metadata schema/kind/fields invalid')
    release = obj['release']
    if not isinstance(release, dict) or set(release) != {'repository', 'tag', 'version', 'source_commit', 'kernel_release'}:
        raise ValueError('external release fields invalid')
    identity(release['repository'], release['tag'], release)
    if not isinstance(obj['slot_files'], dict) or set(obj['slot_files']) != set(FILES):
        raise ValueError('external file set must be exactly five fixed assets')
    for name, row in obj['slot_files'].items():
        check_pin(row, SLOT_MAX if name == 'slot.json' else PAYLOAD_MAX)
    row = obj['slot_build']
    if not isinstance(row, dict) or set(row) != {'member', 'bytes', 'sha256'} or row['member'] != RECEIPT:
        raise ValueError('external slot receipt fields invalid')
    check_pin({k: row[k] for k in ('bytes', 'sha256')}, META_MAX)
    return obj


def create(slot_dir, receipt, repository, tag):
    slot_dir, receipt = Path(slot_dir), Path(receipt)
    raw = read_small(slot_dir/'slot.json', SLOT_MAX)
    if len(raw) > SLOT_MAX:
        raise ValueError('slot manifest exceeds bound')
    slot = strict(raw)
    files = {name: file_pin(slot_dir/name, SLOT_MAX if name == 'slot.json' else PAYLOAD_MAX) for name in FILES}
    if slot.get('files') != {name: files[name] for name in FILES[1:]}:
        raise ValueError('external files differ from slot.json')
    obj = {'schema': 1, 'kind': 'lumenos-external-ab-slot', 'layout': 'ab-1',
           'release': identity(repository, tag, slot), 'slot_files': files,
           'slot_build': {'member': RECEIPT, **file_pin(receipt, META_MAX)}}
    raw = canonical(obj)
    check_external(raw)
    return raw


def check_source(row):
    if not isinstance(row, dict) or set(row) != {'kind', 'member', 'bytes', 'sha256'} or row['kind'] != 'external-ab-slot' or row['member'] != EXTERNAL:
        raise ValueError('external candidate source invalid')
    check_pin({k: row[k] for k in ('bytes', 'sha256')}, META_MAX)


def check_manifest(manifest):
    if type(manifest.get('schema')) is not int or manifest['schema'] != 2:
        raise ValueError('format-2 manifest schema required')
    keys = {'schema', 'profile', 'kernelrelease', 'scope', 'per_unit_firmware_shipped', 'hardware_qualified', 'byte_reproducibility', 'files'}
    if set(manifest) != keys or any(not isinstance(manifest[k], str) or not manifest[k] for k in ('profile', 'kernelrelease', 'scope', 'byte_reproducibility')) or manifest['per_unit_firmware_shipped'] is not False or manifest['hardware_qualified'] is not False:
        raise ValueError('format-2 manifest fields invalid')
    files = manifest.get('files')
    if not isinstance(files, dict) or EXTERNAL not in files or any(n.startswith('image/ab-slot/') or n == 'image/ab-slot' for n in files):
        raise ValueError('format-2 inventory must contain external metadata and no embedded slot')
