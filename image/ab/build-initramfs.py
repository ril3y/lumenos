#!/usr/bin/env python3
"""Build the LumenOS A/B initramfs (layout ab-1): a reproducible gzip'd newc cpio.

Contents: /init (image/ab/initramfs/init.c, compiled static for arm64), the mount
points it uses, and /dev/console (so the kernel gives /init a console before devtmpfs
is mounted). No shell, no modules: the ab1 kernel profile builds in everything /init
needs (loop, overlay, squashfs, erofs, ext4).

    image/ab/build-initramfs.py --out initrd [--cc aarch64-linux-gnu-gcc] [--init PATH]

Every entry is uid/gid 0 with mtime 0, so the same compiled /init gives the same bytes.
"""
import argparse
import gzip
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / 'image/ab/initramfs/init.c'
DIRS = ('dev', 'proc', 'sys', 'userdata', 'newroot')


def _entry(out, ino, name, mode, data=b'', rdev=(0, 0)):
    namez = name.encode() + b'\0'
    header = '070701' + ''.join('%08x' % v for v in (
        ino, mode, 0, 0, 1, 0, len(data), 0, 0, rdev[0], rdev[1], len(namez), 0))
    out.write(header.encode() + namez)
    out.write(b'\0' * (-(110 + len(namez)) % 4))
    out.write(data)
    out.write(b'\0' * (-len(data) % 4))


def cpio(init_bytes):
    out = io.BytesIO()
    ino = 1
    for d in DIRS:
        _entry(out, ino, d, 0o040755); ino += 1
    _entry(out, ino, 'dev/console', 0o020600, rdev=(5, 1)); ino += 1
    _entry(out, ino, 'init', 0o100755, init_bytes); ino += 1
    _entry(out, 0, 'TRAILER!!!', 0)
    return out.getvalue()


def compile_init(cc):
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'init'
        subprocess.run([cc, '-static', '-O2', '-Wall', '-Wextra', '-Werror', '-s',
                        '-ffile-prefix-map=%s=.' % REPO, '-o', str(binary), str(SOURCE)], check=True)
        return binary.read_bytes()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', required=True)
    ap.add_argument('--cc', default='aarch64-linux-gnu-gcc')
    ap.add_argument('--init', help='use this already-compiled /init instead of compiling')
    a = ap.parse_args(argv)
    init_bytes = Path(a.init).read_bytes() if a.init else compile_init(a.cc)
    if init_bytes[:4] != b'\x7fELF' or init_bytes[18:20] != b'\xb7\x00':
        raise SystemExit('/init is not an AArch64 ELF')
    data = gzip.compress(cpio(init_bytes), compresslevel=9, mtime=0)
    with open(a.out, 'xb') as f:
        f.write(data)
    print('%s: %d bytes' % (a.out, len(data)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
