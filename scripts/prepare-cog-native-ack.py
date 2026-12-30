#!/usr/bin/env python3
"""Prepare a disabled Cog source prototype from the exact reviewed upstream tar.
No download, install, image staging, registrar, runtime launch or qualification.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

SOURCE_SHA256 = '31d7079db2eeed790899d2f1f824dd6a54bf30d072d196d737be572f105d99b1'
ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'services/cog-native-ack'
FILES = ('ack-wire.c', 'ack-wire.h', 'ack-client.c', 'ack-client.h',
         'cog-ack-bridge.c', 'cog-ack-bridge.h', 'ack-script.h')

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def prepare(archive, output):
    if digest(archive) != SOURCE_SHA256:
        raise ValueError('Cog upstream archive digest differs')
    # A partial output is deliberately refused rather than silently reused.
    output.mkdir(parents=False, exist_ok=False)
    with tarfile.open(archive, 'r:xz') as tar:
        for member in tar.getmembers():
            if member.name != 'cog-0.18.4' and not member.name.startswith('cog-0.18.4/'):
                raise ValueError('unexpected archive root')
        tar.extractall(output, filter='data')
    source = output / 'cog-0.18.4'
    patch = NATIVE / 'cog-0.18.4-native-ack.patch'
    subprocess.run(['patch', '--batch', '--forward', '-p1', '-i', str(patch)], cwd=source, check=True)
    for name in FILES:
        shutil.copyfile(NATIVE / name, source / 'launcher' / name)
    receipt = {
        'schema': 1, 'scope': 'source-prototype-only',
        'upstream_archive_sha256': SOURCE_SHA256,
        'patch_sha256': digest(patch),
        'native_files': {name: digest(NATIVE / name) for name in FILES},
        'activation': False, 'presentation_qualified': False,
    }
    (output / 'source-receipt.json').write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    return source

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-archive', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    print(prepare(args.source_archive.resolve(), args.output.resolve()))

if __name__ == '__main__':
    main()
