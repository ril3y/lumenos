"""Build a small lumenos-ui release (same format as the real one) for offline tests."""
import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile

FILES = {
    'www/index.html': b'<!doctype html><title>LumenOS</title><p>LumenOS fixture</p>',
    'www/app.js': b'"use strict";',
    'www/logos/LumenOS-daybreak.svg': b'<svg xmlns="http://www.w3.org/2000/svg"/>',
    'lib/lumenos-conditions.py': b'# fixture feeder\n',
}


def build(cache, version='0.1.0', files=None, platform_api=1, extra_members=(), repo='ril3y/lumenos-ui'):
    """Write manifest + archive into cache; return the schema-2 lock bytes pinning them."""
    files = FILES if files is None else files
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    raw = io.BytesIO()
    entries = []
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.PAX_FORMAT) as tar:
        for path, data in sorted(files.items()):
            info = tarfile.TarInfo(path)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
            entries.append({'path': path, 'bytes': len(data), 'mode': '0o644',
                            'sha256': hashlib.sha256(data).hexdigest()})
        for info, data in extra_members:
            tar.addfile(info, io.BytesIO(data) if data is not None else None)
    archive = gzip.compress(raw.getvalue(), mtime=0)
    archive_name = 'lumenos-ui-%s.tar.gz' % version
    manifest = (json.dumps({'schema': 1, 'component': 'ui', 'version': version,
                            'platform_api': platform_api, 'source_commit': 'a' * 40,
                            'archive': {'name': archive_name, 'bytes': len(archive),
                                        'sha256': hashlib.sha256(archive).hexdigest()},
                            'files': entries}, indent=1, sort_keys=True) + '\n').encode()
    manifest_name = 'lumenos-ui-%s.manifest.json' % version
    (cache / archive_name).write_bytes(archive)
    (cache / manifest_name).write_bytes(manifest)
    base = 'https://github.com/%s/releases/download/v%s/' % (repo, version)
    lock = {'schema': 2, 'project': 'lumenos-ui', 'component': 'ui', 'status': 'pinned',
            'release': {'tag': 'v' + version, 'version': version, 'source_commit': 'a' * 40,
                        'platform_api': platform_api,
                        'manifest': {'url': base + manifest_name, 'bytes': len(manifest),
                                     'sha256': hashlib.sha256(manifest).hexdigest()},
                        'archive': {'url': base + archive_name, 'bytes': len(archive),
                                    'sha256': hashlib.sha256(archive).hexdigest()}}}
    return json.dumps(lock).encode()
