#!/usr/bin/env python3
"""Offline format-2 asset inventory/statement verification; NEVER publishes or signs.

The publisher refuses format 2 until a separately reviewed installer bridge and
finite installed host-tool policy ship. This inventory is evidence, not that gate.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT/path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


S = load('format2_statement', 'image/make-release-statement.py')
F = S._MC.FMT
P = load('format2_os_release', 'image/prepare-os-release.py')


def plan(work, version, signers=ROOT/'release/allowed_signers', channel_dir=None):
    work = Path(work)
    statement = S.build(work, version)
    if statement['schema'] != 2:
        raise ValueError('offline format-2 inventory requires format 2')
    raw = F.read_small(work/'release-statement.json', 128*1024)
    signature = F.read_small(work/'release-statement.json.sig', 16*1024)
    if not 0 < len(raw) <= 128*1024 or not 0 < len(signature) <= 16*1024 or raw != S.canonical(statement):
        raise ValueError('signed statement is oversized or not this exact canonical candidate statement')
    device = P.load('format2_device', 'scripts/make-os-channel.py').S
    device.U.verify_signature(raw, signature, Path(signers), S.NAMESPACE)
    desc = statement['candidate_descriptor']; gh = desc['github']
    record_name = gh['asset'][:-4]+'.release.json'
    record_raw = F.read_small(work/record_name, 64*1024)
    record = F.strict(record_raw)
    expected_record = dict(schema=2, repository=gh['repository'], tag=gh['tag'], asset=gh['asset'],
                           **desc['archive'], release_manifest_sha256=desc['release_manifest_sha256'])
    if record != expected_record:
        raise ValueError('download record differs from frozen descriptor')
    paths = [work/gh['asset'], work/record_name, work/'candidate-descriptor.json',
             work/'ab-slot-descriptor.json', work/'release-statement.json', work/'release-statement.json.sig',
             *(work/'ab-slot'/name for name in F.FILES)]
    if channel_dir is not None:
        directory = Path(channel_dir)
        P.check_dir(directory, work, signers, desc['archive']['sha256'])
        paths += [path for path in sorted(directory.iterdir()) if path.name != 'slot.json']
    names = [path.name for path in paths]
    if len(names) != len(set(names)):
        raise ValueError('release asset basename collision')
    assets = {path.name: F.file_pin(path) for path in paths}
    expected_pins = {gh['asset']: desc['archive'], record_name: F.pin(record_raw),
                     'candidate-descriptor.json': F.pin(S.canonical(desc)),
                     'release-statement.json': F.pin(raw), 'release-statement.json.sig': F.pin(signature),
                     'slot.json': statement['ab1']['slot_json'], **statement['ab1']['slot_files']}
    if any(assets[name] != expected for name, expected in expected_pins.items()):
        raise ValueError('candidate input changed during offline planning')
    return {'schema': 1, 'kind': 'lumenos-format2-offline-asset-plan', 'repository': gh['repository'],
            'tag': gh['tag'], 'source_commit': desc['source_commit'], 'installer_format': 2,
            'publication_available': False,
            'reason': 'reviewed installer bridge and finite host-tool policy are not shipped',
            'assets': assets,
            'upload_bytes': sum(row['bytes'] for row in assets.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path); parser.add_argument('--version', required=True)
    parser.add_argument('--signers', type=Path, default=ROOT/'release/allowed_signers')
    parser.add_argument('--channel-dir', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(plan(args.work, args.version, args.signers, args.channel_dir), sort_keys=True, indent=2))
    except (OSError, ValueError, S.Refused) as error:
        parser.exit(1, str(error)+'\n')


if __name__ == '__main__':
    main()
