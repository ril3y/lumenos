#!/usr/bin/env python3
"""Copy one named GPT partition out of a whole-eMMC backup image.

Reads the image's own primary GPT (no offsets are assumed), finds the partition by
name, and writes its bytes to a NEW file. The source is opened read-only. Pure Python,
no sfdisk or root needed.

    scripts/extract-partition.py mmcblk2.img boot_a boot_a.img
    scripts/extract-partition.py mmcblk2.img --list

Refuses if the GPT header or entry-array CRC is wrong, if the name is missing or not
unique, if the partition runs past the end of the image, or if the output exists.
"""
import argparse
import os
import struct
import sys
import zlib

SECTOR = 512
HEADER = struct.Struct('<8sIIIIQQQQ16sQIII')


def read_gpt(f):
    f.seek(SECTOR)
    raw = f.read(SECTOR)
    (sig, _rev, hsize, hcrc, _r, _cur, _bak, _first, _last, _guid,
     entries_lba, count, esize, ecrc) = HEADER.unpack_from(raw)
    if sig != b'EFI PART':
        raise SystemExit('no GPT signature at LBA 1')
    if not 92 <= hsize <= SECTOR or esize < 128 or not 0 < count <= 1024:
        raise SystemExit('implausible GPT header')
    head = bytearray(raw[:hsize])
    head[16:20] = b'\0\0\0\0'
    if zlib.crc32(head) != hcrc:
        raise SystemExit('GPT header CRC mismatch')
    f.seek(entries_lba * SECTOR)
    table = f.read(count * esize)
    if len(table) != count * esize or zlib.crc32(table) != ecrc:
        raise SystemExit('GPT entry array CRC mismatch')
    parts = []
    for i in range(count):
        e = table[i * esize:(i + 1) * esize]
        if e[:16] == b'\0' * 16:
            continue
        first, last = struct.unpack_from('<QQ', e, 32)
        name = e[56:128].decode('utf-16-le', errors='replace').split('\0', 1)[0]
        parts.append({'index': i + 1, 'name': name, 'first_lba': first, 'last_lba': last,
                      'offset': first * SECTOR, 'length': (last - first + 1) * SECTOR})
    return parts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('image')
    ap.add_argument('name', nargs='?')
    ap.add_argument('output', nargs='?')
    ap.add_argument('--list', action='store_true', help='print the partition table and exit')
    a = ap.parse_args(argv)
    with open(a.image, 'rb') as f:
        size = os.fstat(f.fileno()).st_size
        parts = read_gpt(f)
        if a.list or not a.name:
            for p in parts:
                print('%2d %-12s offset=%-12d length=%d' % (p['index'], p['name'], p['offset'], p['length']))
            return 0
        if not a.output:
            ap.error('output path required')
        match = [p for p in parts if p['name'] == a.name]
        if len(match) != 1:
            raise SystemExit('partition %r found %d times' % (a.name, len(match)))
        p = match[0]
        if p['offset'] + p['length'] > size:
            raise SystemExit('partition %s runs past the end of the image (truncated capture?)' % a.name)
        fd = os.open(a.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as out:
            f.seek(p['offset'])
            left = p['length']
            while left:
                chunk = f.read(min(left, 1 << 20))
                if not chunk:
                    raise SystemExit('short read')
                out.write(chunk)
                left -= len(chunk)
            out.flush()
            os.fsync(out.fileno())
    print('%s: %d bytes from offset %d -> %s' % (a.name, p['length'], p['offset'], a.output))
    return 0


if __name__ == '__main__':
    sys.exit(main())
