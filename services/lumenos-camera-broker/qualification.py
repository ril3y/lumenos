"""Static image payload/unit pins, not effective systemd-policy attestation. Default denial on mismatch."""
import hashlib
import os
from pathlib import Path
import re
import stat

import wire

CAPS = {'device': '/dev/video10', 'source_format': 'UYVY', 'source_width': 1920, 'source_height': 1080,
        'source_fps': 30, 'rotation': 'clockwise', 'width': 540, 'height': 960, 'record_fps': 15, 'preview_fps': 8,
        'encoder': 'x264-baseline-avc'}
FILES = ('entry.py', 'broker.py', 'storage.py', 'wire.py', 'mp4.py', 'worker.py', 'qualification.py')
UNITS = ('lumenos-camera-broker.service', 'lumenos-camera-broker.socket')
CHECKS = ('source_format_isolation', 'lease_and_group_stop', 'retention_and_pins', 'owner_only_delivery', 'cpu_under_load')
UNIT_ROOTS = ('/etc/systemd/system', '/run/systemd/system', '/usr/local/lib/systemd/system',
              '/usr/lib/systemd/system', '/lib/systemd/system')
HEX = re.compile(r'[0-9a-f]{64}\Z')


def qualified(receipt, source, units, *, owner=0, kernel=None, kernel_version=None, source_commit=None, unit_roots=None):
    """Trusted image paths only; no environment or request chooses these in production."""
    fd = None
    try:
        fd = os.open(receipt, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        info = os.fstat(fd)
        if not (stat.S_ISREG(info.st_mode) and info.st_uid == owner and info.st_nlink == 1
                and not info.st_mode & 0o022 and 0 < info.st_size <= 16384):
            return False
        raw = os.read(fd, 16385)
        if len(raw) != info.st_size:
            return False
        value = wire.strict(raw)
        if set(value) != {'schema', 'component', 'source_commit', 'kernel_release', 'kernel_version', 'caps', 'files', 'units', 'checks', 'evidence_sha256'}:
            return False
        if (type(value['schema']) is not int or value['schema'] != 1 or value['component'] != 'lumenos-camera-broker'
                or type(value['source_commit']) is not str or not re.fullmatch(r'[0-9a-f]{40}', value['source_commit'])
                or value['source_commit'] != source_commit
                or value['kernel_release'] != (kernel or os.uname().release)
                or value['kernel_version'] != (kernel_version or os.uname().version)
                or value['caps'] != CAPS or any(type(value['caps'][k]) is not type(CAPS[k]) for k in CAPS)
                or type(value['evidence_sha256']) is not str or not HEX.fullmatch(value['evidence_sha256'])
                or type(value['checks']) is not dict or set(value['checks']) != set(CHECKS)
                or any(value['checks'][k] is not True for k in CHECKS)
                or type(value['files']) is not dict or set(value['files']) != set(FILES)
                or type(value['units']) is not dict or set(value['units']) != set(UNITS)):
            return False
        for folder, names, pins in [(Path(source), FILES, value['files']), (Path(units), UNITS, value['units'])]:
            for name in names:
                digest = pins[name]
                if type(digest) is not str or not HEX.fullmatch(digest):
                    return False
                path = folder / name
                item = path.lstat()
                if not (stat.S_ISREG(item.st_mode) and item.st_uid == owner and not item.st_mode & 0o022
                        and item.st_size <= 256 * 1024 and hashlib.sha256(path.read_bytes()).hexdigest() == digest):
                    return False
        # Reject known override locations, including type-wide and dash-prefix
        # drop-ins. These static checks still do not read systemd's effective
        # runtime properties; the qualification evidence must measure those.
        roots = [Path(units), *(Path(p) for p in (UNIT_ROOTS if unit_roots is None else unit_roots))]
        dropins = {'service.d', 'socket.d'}
        for name in UNITS:
            stem, suffix = name.rsplit('.', 1)
            dropins.add(name + '.d')
            parts = stem.split('-')
            dropins.update('-'.join(parts[:n]) + '-.' + suffix + '.d' for n in range(1, len(parts)))
        if any((root / directory).exists() for root in roots for directory in dropins):
            return False
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False
    finally:
        if fd is not None:
            os.close(fd)
