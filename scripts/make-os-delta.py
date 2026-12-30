#!/usr/bin/env python3
"""Build deterministic optional exact-base root-image recipe artifacts (never sign them)."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('os_delta_tool', REPO / 'services/lumenos-update/os_delta.py')
D = importlib.util.module_from_spec(spec); spec.loader.exec_module(D)
ALGORITHM, MAX_PACK, MAX_OPS = D.ALGORITHM, D.MAX_PACK, D.MAX_OPS
need, canonical, file_pin, validate = D.need, D.canonical, D.file_pin, D.validate


def chunks(scanner, path, average):
    # Server-side matching only. Nothing here executes in the proposed device applier.
    proc = subprocess.Popen([str(scanner), str(path), str(average)], stdout=subprocess.PIPE, text=True)
    position = 0
    try:
        for line in proc.stdout:
            offset, size = map(int, line.split())
            need(offset == position and 0 < size <= average * 4, 'scanner rows invalid')
            position += size
            yield offset, size
        need(proc.wait() == 0 and position == path.stat().st_size, 'scanner incomplete')
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.terminate()
        proc.wait()


def generate(seed_path, target_path, scanner, average, directory):
    need(type(average) is int and 4096 <= average <= 1048576 and not average & (average - 1), 'average invalid')
    for path in (seed_path, target_path):
        need(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= D.MAX_IMAGE,
             'regular bounded root image required')
    directory.mkdir()
    base_index, seed_hash, target_hash = {}, hashlib.sha256(), hashlib.sha256()
    with seed_path.open('rb') as seed:
        for offset, size in chunks(scanner, seed_path, average):
            data = os.pread(seed.fileno(), size, offset)
            need(len(data) == size, 'generator seed short read')
            seed_hash.update(data)
            base_index.setdefault((hashlib.sha256(data).digest(), size), []).append(offset)
    ops, literal_bytes, reused = [], 0, 0
    with target_path.open('rb') as target, (directory / 'literal.pack').open('xb') as pack:
        for dst, size in chunks(scanner, target_path, average):
            data = os.pread(target.fileno(), size, dst)
            need(len(data) == size, 'generator target short read')
            target_hash.update(data)
            options = base_index.get((hashlib.sha256(data).digest(), size))
            if options:
                previous_end = ops[-1]['offset'] + ops[-1]['bytes'] if ops and ops[-1]['op'] == 'COPY' else None
                offset = previous_end if previous_end in options else options[0]
                op = {'op': 'COPY', 'dst': dst, 'offset': offset, 'bytes': size}
                reused += size
            else:
                op = {'op': 'DATA', 'dst': dst, 'offset': literal_bytes, 'bytes': size}
                need(literal_bytes + size <= MAX_PACK, 'literal pack exceeds optimization bound')
                pack.write(data)
                literal_bytes += size
            if (ops and ops[-1]['op'] == op['op'] and ops[-1]['offset'] + ops[-1]['bytes'] == op['offset']
                    and ops[-1]['dst'] + ops[-1]['bytes'] == op['dst']):
                ops[-1]['bytes'] += size
            else:
                need(len(ops) < MAX_OPS, 'operation count exceeds optimization bound')
                ops.append(op)
    recipe = {'schema': 1, 'algorithm': ALGORITHM,
              'base': {'bytes': seed_path.stat().st_size, 'sha256': seed_hash.hexdigest()},
              'target': {'bytes': target_path.stat().st_size, 'sha256': target_hash.hexdigest()},
              'pack': file_pin(directory / 'literal.pack'), 'ops': ops}
    raw = canonical(recipe)
    (directory / 'recipe.json').write_bytes(raw)
    expected = {key: recipe[key] for key in ('algorithm', 'base', 'target', 'pack')}
    expected['recipe'] = {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    validate(raw, expected)
    (directory / 'pins.json').write_bytes(canonical(expected))
    return {'algorithm': ALGORITHM, 'average_parameter': average, 'ops': len(ops),
            'recipe_bytes': len(raw), 'pack_bytes': literal_bytes, 'download_bytes': len(raw) + literal_bytes,
            'reused_bytes': reused, 'target_bytes': recipe['target']['bytes'],
            'target_sha256': recipe['target']['sha256']}



def artifacts(seed, target, scanner, directory, average=4096):
    """The complete optional artifact set; no paths, clocks or host identity serialized."""
    scanner = Path(scanner).resolve(strict=True)
    try:
        result = generate(seed, target, scanner, average, directory)
        pins = D.parse((directory / 'pins.json').read_bytes())
        stem = 'root.img.from-' + pins['base']['sha256']
        refs = {}
        for kind, old, suffix in (('recipe', 'recipe.json', 'recipe.json'),
                                  ('pack', 'literal.pack', 'literal.pack')):
            name = stem + '.' + suffix
            (directory / old).rename(directory / name)
            refs[kind] = {'file': name, **pins[kind]}
        row = {**pins['base'], **refs}
        offer = D.offer({'schema': 1, 'algorithm': D.ALGORITHM, 'file': 'root.img', 'bases': [row]})
        need(refs['recipe']['bytes'] + refs['pack']['bytes'] < pins['target']['bytes'],
             'optimization is not smaller than full target')
        (directory / 'pins.json').unlink()
        (directory / 'delta.json').write_bytes(D.canonical(offer))
        return result
    except BaseException:
        # A failed generation may leave partial output. Retry requires a fresh
        # directory; never claim or remove an existing output on the caller's behalf.
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=Path, required=True)
    parser.add_argument('--target', type=Path, required=True)
    parser.add_argument('--scanner', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--average', type=int, default=4096)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(artifacts(args.seed, args.target, args.scanner, args.out, args.average), sort_keys=True))
    except (D.RecipeError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, 'make-os-delta: ' + str(exc) + '\n')


if __name__ == '__main__':
    main()
