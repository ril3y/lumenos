#!/usr/bin/env python3
"""Build the current userland button daemon; never execute the ARM64 output.

The kernel can be reused across OS builds. Its archived helper must not silently
replace a newer button protocol, so all image construction paths call this step.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / 'tools/mirror-buttond/mirror-buttond.c'
TOOLCHAIN_LOCK = REPO / 'build/locks/kernel-sources.json'
BUILD_ENV = {'PATH': os.defpath, 'LANG': 'C', 'LC_ALL': 'C', 'SOURCE_DATE_EPOCH': '0'}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def compiler_identity(compiler, lock):
    def output(*args):
        return subprocess.check_output(list(args), text=True, env=BUILD_ENV).splitlines()[0].strip()
    version, target = output(compiler, '-dumpfullversion'), output(compiler, '-dumpmachine')
    if version != lock['gcc_version'] or target != lock['target']:
        raise ValueError('button compiler version/target differs from reviewed toolchain')
    linker = output(compiler, '-print-prog-name=ld')
    linker = shutil.which(linker, path=os.defpath) if not os.path.isabs(linker) else linker
    if linker is None or not Path(linker).is_file():
        raise ValueError('button linker missing')
    linker_version = output(linker, '--version')
    if not re.search(r'\b' + re.escape(lock['binutils_version']) + r'$', linker_version):
        raise ValueError('button linker version differs from reviewed toolchain')
    return {'gcc': output(compiler, '--version'), 'gcc_version': version, 'target': target,
            'gcc_sha256': sha(Path(compiler).resolve()), 'ld': linker_version,
            'ld_sha256': sha(Path(linker).resolve())}


def build(root, receipt=None, compiler='aarch64-linux-gnu-gcc'):
    root = Path(root).resolve(strict=True)
    lock = json.loads(TOOLCHAIN_LOCK.read_bytes())
    if lock['inputs'].get('tools/mirror-buttond/mirror-buttond.c') != sha(SOURCE):
        raise ValueError('button source differs from the reviewed input lock')
    cc = shutil.which(compiler)
    if cc is None:
        raise ValueError('ARM64 C compiler required for the button helper')
    toolchain = compiler_identity(cc, lock['toolchain'])
    with tempfile.TemporaryDirectory(prefix='lumenos-button-build-') as temp:
        output = Path(temp) / 'mirror-buttond'
        command = [cc, '-O2', '-Wall', '-Wextra', '-Werror', '-fPIE', '-pie',
                   '-Wl,-z,relro,-z,now', '-ffile-prefix-map=' + str(REPO) + '=/src/lumenos',
                   str(SOURCE), '-o', str(output)]
        subprocess.run(command, check=True, env=BUILD_ENV,
                       capture_output=True)
        raw = output.read_bytes()
        if len(raw) > 512 * 1024 or raw[:6] != b'\x7fELF\x02\x01' or struct.unpack_from('<HH', raw, 16) != (3, 183):
            raise ValueError('ARM64 PIE button helper required')
        reader = shutil.which('readelf') or shutil.which('aarch64-linux-gnu-readelf')
        if reader is None:
            raise ValueError('readelf required')
        dynamic = subprocess.check_output([reader, '-d', str(output)], text=True)
        needed = sorted(line.split('[', 1)[1].split(']', 1)[0]
                        for line in dynamic.splitlines() if '(NEEDED)' in line)
        if needed != ['libc.so.6']:
            raise ValueError('unexpected button helper dependencies')
        path = root / 'usr/local/sbin/mirror-buttond'
        for parent in (root / 'usr', root / 'usr/local', root / 'usr/local/sbin'):
            if parent.is_symlink():
                raise ValueError('button destination has symlink parent')
            parent.mkdir(exist_ok=True, mode=0o755)
        if path.is_symlink():
            raise ValueError('button destination is a symlink')
        path.write_bytes(raw)
        path.chmod(0o755)
        os.chown(path, 0, 0)
        record = {'schema': 1, 'source_sha256': sha(SOURCE), 'sha256': sha(path), 'bytes': len(raw),
                  'compiler': toolchain['gcc'], 'compiler_sha256': toolchain['gcc_sha256'], 'needed': needed,
                  'toolchain': toolchain, 'toolchain_lock_sha256': sha(TOOLCHAIN_LOCK),
                  'target_execution': False, 'local_stop': '/run/lumenos-media-local-stop'}
        installed = root / 'usr/share/lumenos/button-component.json'
        for parent in (root / 'usr/share', root / 'usr/share/lumenos'):
            if parent.is_symlink():
                raise ValueError('button receipt has symlink parent')
            parent.mkdir(exist_ok=True, mode=0o755)
        if installed.is_symlink():
            raise ValueError('button receipt is a symlink')
        data = (json.dumps(record, sort_keys=True, indent=2) + '\n').encode()
        installed.write_bytes(data)
        installed.chmod(0o644)
        os.chown(installed, 0, 0)
        if receipt is not None:
            Path(receipt).write_bytes(data)
        return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--receipt', type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.root, args.receipt), sort_keys=True))
