#!/usr/bin/env python3
"""Bind expanded ext4 geometry/hash before compression, using a regular image."""
import argparse
import hashlib
import json
from pathlib import Path
import stat
import struct


def geometry(header):
    """(block_bytes, image bytes) from the 1024-byte ext4 superblock at offset 1024."""
    if len(header) != 1024 or header[56:58] != b'\x53\xef':
        raise ValueError('rootfs is not ext4')
    shift = struct.unpack_from('<I', header, 24)[0]
    if shift > 6:
        raise ValueError('invalid ext4 block size')
    block = 1024 << shift
    count = struct.unpack_from('<I', header, 4)[0]
    if struct.unpack_from('<I', header, 96)[0] & 0x80:
        count |= struct.unpack_from('<I', header, 336)[0] << 32
    return block, count * block


def inspect(path):
    path = Path(path)
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError('rootfs receipt requires a regular image')
    with path.open('rb') as stream:
        stream.seek(1024)
        block, size = geometry(stream.read(1024))
        count = size // block
        if size != path.stat().st_size:
            raise ValueError('ext4 geometry/image length mismatch')
        stream.seek(0); sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'schema': 1, 'filesystem': 'ext4', 'bytes': count * block,
            'block_bytes': block, 'sha256': sha,
            'scope': 'generic expanded input; per-unit provisioning requires a new final digest'}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--image', type=Path, required=True); p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    args.output.write_text(json.dumps(inspect(args.image), sort_keys=True, indent=2) + '\n')
