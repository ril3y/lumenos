#!/usr/bin/env python3
"""Export an existing generic installer bundle as a deterministic GitHub asset.

No rebuild, publication, device access, per-unit firmware or operator settings.
The descriptor's two SHA256 pins must be distributed through a reviewed channel.
"""
import argparse
import hashlib
import json
import importlib.util
import os
from pathlib import Path
import stat
import tarfile
import re


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def export(bundle, archive, repository, tag, installer_format=1):
    if (not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}', repository)
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', tag) or tag.lower() == 'latest'):
        raise ValueError('fixed GitHub repository/tag required')
    if type(installer_format) is not int or installer_format not in (1, 2):
        raise ValueError('unsupported installer format')
    bundle, archive = Path(bundle).absolute(), Path(archive).absolute()
    manifest = bundle / 'release-manifest.json'
    if installer_format == 2:
        spec = importlib.util.spec_from_file_location('candidate_format', Path(__file__).resolve().parents[1]/'image/candidate-format.py')
        fmt = importlib.util.module_from_spec(spec); spec.loader.exec_module(fmt)
        manifest_raw = fmt.read_small(manifest, 4*1024*1024)
        data = fmt.strict(manifest_raw)
    else:
        manifest_raw = manifest.read_bytes()
        data = json.loads(manifest_raw)
    if (type(data.get('schema')) is not int or data.get('schema') != installer_format or data.get('per_unit_firmware_shipped') is not False
            or data.get('hardware_qualified') is not False or not data.get('files')):
        raise ValueError('only a generic unpersonalized release can be exported')
    if installer_format == 2:
        if archive.name != 'lumenos-mirror-'+tag+'.tar' or len(archive.name) > 150:
            raise ValueError('format-2 archive basename must match its fixed tag')
        fmt.check_manifest(data)
        external = fmt.check_external(fmt.read_small(bundle/fmt.EXTERNAL, fmt.META_MAX))
        if (external['release']['repository'], external['release']['tag']) != (repository, tag):
            raise ValueError('external release repository/tag differs')
    names = sorted(set(data['files']) | {'release-manifest.json', 'SHA256SUMS'})
    if len(names) != len(data['files']) + 2 or len(names) > 4098:
        raise ValueError('invalid release inventory')
    for name in names:
        if (not isinstance(name, str) or name.startswith('/') or '\\' in name
                or any(p in ('', '.', '..') for p in name.split('/'))):
            raise ValueError('unsafe release path')
        path = bundle / name
        if any(p.is_symlink() for p in [path, *path.parents] if p != bundle.parent):
            raise ValueError('release links are forbidden')
        if not stat.S_ISREG(path.stat().st_mode) or not 0 < path.stat().st_size <= 2 * 1024**3:
            raise ValueError('release contains a special/oversized file')
        if name in data['files'] and digest(path) != data['files'][name]:
            raise ValueError('release component hash mismatch: ' + name)
    if (archive.suffix != '.tar' or archive.name in names or archive.exists()
            or archive.with_suffix('.release.json').exists()):
        raise ValueError('new .tar output required')
    # File entries only: canonical uid/gid/mode/mtime and no PAX/operator metadata.
    fd = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'wb') as output:
            with tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as tar:
                for name in names:
                    path = bundle / name
                    info = tarfile.TarInfo(name)
                    info.size = path.stat().st_size
                    info.mode, info.uid, info.gid, info.mtime = 0o644, 0, 0, 0
                    with path.open('rb') as source:
                        tar.addfile(info, source)
            output.flush()
            os.fsync(output.fileno())
        # Recheck the actual archive, so a concurrently changed source cannot
        # publish a valid-looking outer digest around an invalid inner bundle.
        with tarfile.open(archive, 'r:') as tar:
            if tar.getnames() != names or tar.extractfile('release-manifest.json').read() != manifest_raw:
                raise ValueError('archived manifest/inventory changed')
            for name, want in data['files'].items():
                with tar.extractfile(name) as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != want:
                        raise ValueError('archived component changed during export')
        descriptor = {'schema': installer_format, 'repository': repository, 'tag': tag,
                      'asset': archive.name, 'bytes': archive.stat().st_size,
                      'sha256': digest(archive), 'release_manifest_sha256': hashlib.sha256(manifest_raw).hexdigest()}
        path = archive.with_suffix('.release.json')
        with path.open('x') as output:
            json.dump(descriptor, output, indent=2, sort_keys=True)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        return descriptor
    except BaseException:
        # A failed export is not silently reusable as a release asset.
        if archive.exists() and not archive.with_suffix('.tar.INCOMPLETE').exists():
            archive.rename(archive.with_suffix('.tar.INCOMPLETE'))
        raise


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--bundle', type=Path, required=True)
    p.add_argument('--archive', type=Path, required=True)
    p.add_argument('--repository', required=True)
    p.add_argument('--tag', required=True)
    p.add_argument('--installer-format', type=int, choices=(1, 2), default=1)
    a = p.parse_args()
    print(json.dumps(export(a.bundle, a.archive, a.repository, a.tag, a.installer_format), indent=2))
