#!/usr/bin/env python3
"""Measurement-only CDC copy/reuse experiment; not a deployed delta format.

build: chunks old/new files, writes a target index plus missing unique chunks.
apply: rescans old, streams local/pack chunks to output, verifying each hash.
No whole input is loaded or mmap'd. Run each phase with /usr/bin/time -v.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess

INDEX = b'LCDCv1\0\0'
PACK = b'LCDPP1\0\0'
ROW = struct.Struct('<32sI')


def chunk_rows(scanner, source, avg, rows_path):
    with rows_path.open('xb') as out:
        subprocess.run([scanner, str(source), str(avg)], stdout=out, check=True)
    offset = 0
    with rows_path.open() as rows:
        for line in rows:
            pos, length = map(int, line.split())
            assert pos == offset and 0 < length <= avg * 4
            offset += length
            yield pos, length
    assert offset == source.stat().st_size


def seed_index(scanner, source, avg, rows_path):
    found = {}
    count = 0
    with source.open('rb') as inp:
        for pos, length in chunk_rows(scanner, source, avg, rows_path):
            data = inp.read(length)
            assert len(data) == length
            found.setdefault((hashlib.sha256(data).digest(), length), pos)
            count += 1
    return found, count


def build(a):
    a.work.mkdir()
    seed, old_count = seed_index(a.scanner, a.old, a.avg, a.work / 'old.rows')
    index, pack = a.work / 'target.index', a.work / 'missing.pack'
    added, total, reused_bytes, unique_bytes, chunks = set(), 0, 0, 0, 0
    new_hash = hashlib.sha256()
    with index.open('xb') as idx, pack.open('xb') as payload, a.new.open('rb') as source:
        idx.write(INDEX + struct.pack('<IIQ', a.avg, 0, a.new.stat().st_size))
        payload.write(PACK + struct.pack('<I', 0))
        for pos, length in chunk_rows(a.scanner, a.new, a.avg, a.work / 'new.rows'):
            data = source.read(length)
            assert len(data) == length
            new_hash.update(data)
            digest = hashlib.sha256(data).digest()
            key = digest, length
            idx.write(ROW.pack(digest, length))
            total += length
            chunks += 1
            if key in seed:
                reused_bytes += length
            elif key not in added:
                payload.write(ROW.pack(digest, length))
                payload.write(data)
                added.add(key)
                unique_bytes += length
        assert total == a.new.stat().st_size
        idx.seek(12)
        idx.write(struct.pack('<I', chunks))
        payload.seek(8)
        payload.write(struct.pack('<I', len(added)))
    result = {'algorithm': 'measurement-only Gear CDC, min=avg/4, max=avg*4',
              'average_parameter': a.avg, 'old_chunks': old_count, 'new_chunks': chunks,
              'seed_reused_bytes': reused_bytes, 'unique_missing_chunks': len(added),
              'unique_missing_bytes': unique_bytes, 'index_bytes': index.stat().st_size,
              'pack_bytes': pack.stat().st_size,
              'download_bytes': index.stat().st_size + pack.stat().st_size,
              'target_bytes': total, 'target_sha256': new_hash.hexdigest()}
    (a.work / 'build.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


def apply(a):
    with a.index.open('rb') as idx:
        assert idx.read(8) == INDEX
        avg, count, size = struct.unpack('<IIQ', idx.read(16))
    seed, old_count = seed_index(a.scanner, a.old, avg, a.out.with_suffix('.seed.rows'))
    packed = {}
    with a.pack.open('rb') as inp:
        assert inp.read(8) == PACK
        missing, = struct.unpack('<I', inp.read(4))
        for _ in range(missing):
            digest, length = ROW.unpack(inp.read(ROW.size))
            assert 0 < length <= avg * 4
            packed[(digest, length)] = inp.tell()
            inp.seek(length, 1)
        assert inp.tell() == a.pack.stat().st_size
    target_hash = hashlib.sha256()
    written, reused = 0, 0
    with a.out.open('xb') as out, a.old.open('rb') as old, a.pack.open('rb') as payload, a.index.open('rb') as idx:
        idx.seek(24)
        for _ in range(count):
            digest, length = ROW.unpack(idx.read(ROW.size))
            key = digest, length
            assert 0 < length <= avg * 4
            if key in seed:
                old.seek(seed[key])
                data = old.read(length)
                reused += length
            else:
                payload.seek(packed[key])
                data = payload.read(length)
            assert len(data) == length and hashlib.sha256(data).digest() == digest
            assert written + length <= size
            out.write(data)
            target_hash.update(data)
            written += length
        assert not idx.read(1) and written == size
    result = {'output_bytes': written, 'output_sha256': target_hash.hexdigest(),
              'seed_reused_bytes': reused, 'old_chunks_scanned': old_count}
    print(json.dumps(result, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='op', required=True)
    b = sub.add_parser('build')
    b.add_argument('--old', required=True, type=Path)
    b.add_argument('--new', required=True, type=Path)
    b.add_argument('--avg', required=True, type=int)
    b.add_argument('--work', required=True, type=Path)
    b.add_argument('--scanner', required=True)
    r = sub.add_parser('apply')
    r.add_argument('--old', required=True, type=Path)
    r.add_argument('--index', required=True, type=Path)
    r.add_argument('--pack', required=True, type=Path)
    r.add_argument('--out', required=True, type=Path)
    r.add_argument('--scanner', required=True)
    a = p.parse_args()
    if a.op == 'build': build(a)
    else: apply(a)


if __name__ == '__main__':
    main()
