#!/usr/bin/env python3
"""Compile-only host Cog/WPE source gate using an explicitly supplied private SDK.
Does not execute Cog, install files, stage an image or establish presentation proof.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def run(command, env, log):
    result = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    with log.open('a') as out:
        out.write('$ ' + ' '.join(map(str, command)) + '\n' + result.stdout)
    result.check_returncode()
    return result.stdout.strip()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-archive', type=Path, required=True)
    parser.add_argument('--sdk-prefix', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    sdk, output = args.sdk_prefix.resolve(), args.output.resolve()
    spec = importlib.util.spec_from_file_location('prepare_cog', ROOT / 'scripts/prepare-cog-native-ack.py')
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    source = prepare.prepare(args.source_archive.resolve(), output)
    env = dict(os.environ,
               PYTHONPATH=str(sdk / 'usr/lib/python3/dist-packages'),
               PKG_CONFIG_PATH=str(sdk / 'usr/lib/x86_64-linux-gnu/pkgconfig'))
    log = output / 'compile.log'
    meson = sdk / 'usr/bin/meson'
    assert run([sys.executable, str(meson), '--version'], env, log) == '1.7.0'
    versions = {}
    for package, expected in [('wpe-webkit-2.0', '2.48.3'), ('wpe-1.0', '1.16.2'),
                              ('wpebackend-fdo-1.0', '1.16.0'), ('libsoup-3.0', '3.6.5')]:
        versions[package] = run(['pkg-config', '--modversion', package], env, log)
        if versions[package] != expected:
            raise ValueError(f'{package} version differs from reviewed build inputs')
    build = output / 'build'
    run([sys.executable, str(meson), 'setup', str(build), str(source),
         '-Dnative_renderer_ack=true', '-Dwpe_api=2.0', '-Dplatforms=wayland',
         '-Ddocumentation=false', '-Dmanpages=false'], env, log)
    run(['ninja', '-C', str(build)], env, log)
    binaries = ('launcher/cog', 'core/libcogcore.so.9.2.7', 'platform/wayland/libcogplatform-wl.so')
    headers = {str(p.relative_to(sdk)): sha(p) for p in sorted((sdk / 'usr/include').rglob('*')) if p.is_file()}
    receipt = {'schema': 1, 'scope': 'native-host-compile-only', 'versions': versions,
               'compiler': run(['cc', '--version'], env, log).splitlines()[0],
               'source_receipt_sha256': sha(output / 'source-receipt.json'),
               'sdk_headers': headers,
               'outputs': {name: sha(build / name) for name in binaries},
               'cog_executed': False, 'presentation_qualified': False,
               'webkit_ipc_world_tested': False, 'image_or_arm_abi_qualified': False}
    (output / 'build-receipt.json').write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    print(output / 'build-receipt.json')

if __name__ == '__main__':
    main()
