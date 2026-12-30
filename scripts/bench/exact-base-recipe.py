#!/usr/bin/env python3
"""Measurement-only exact-base COPY/DATA recipe; never installed or used by an updater.

Generator uses the server-side Gear scanner. Applier uses stdlib held-fd
pread/pwrite only, with no device-side chunking, tar extraction or native decoder.
Outer pins stand in for an already admitted signed channel in this benchmark.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time

ALGORITHM = 'exact-base-recipe-v1'
MAX_RECIPE = 8 * 1024 * 1024
MAX_PACK = 64 * 1024 * 1024
MAX_OPS = 65536
MAX_IMAGE = 8 * 1024 ** 3  # benchmark optimization ceiling; does not change MAX_FILE in product
BUFFER = 1024 * 1024
HEX = re.compile(r'[0-9a-f]{64}\Z')


class RecipeError(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise RecipeError(message)


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')


def unique(rows):
    result = {}
    for key, value in rows:
        need(key not in result, 'duplicate JSON field')
        result[key] = value
    return result


def reject_number(_value):
    raise RecipeError('non-integer JSON number')


def parse(raw):
    need(type(raw) is bytes and 0 < len(raw) <= MAX_RECIPE, 'recipe size invalid')
    try:
        return json.loads(raw, object_pairs_hook=unique, parse_float=reject_number,
                          parse_constant=reject_number)
    except (UnicodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise RecipeError('recipe JSON invalid: ' + str(exc)) from None


def exact(value, keys):
    need(type(value) is dict and set(value) == set(keys), 'fields invalid')


def pin_valid(value, low, high):
    exact(value, ('bytes', 'sha256'))
    need(type(value['bytes']) is int and low <= value['bytes'] <= high
         and type(value['sha256']) is str and HEX.fullmatch(value['sha256']), 'pin invalid')


def hash_fd(fd):
    size = os.fstat(fd).st_size
    digest, offset = hashlib.sha256(), 0
    while offset < size:
        raw = os.pread(fd, min(BUFFER, size - offset), offset)
        need(raw, 'short input while hashing')
        digest.update(raw)
        offset += len(raw)
    return digest.hexdigest()


def bounded_file(path):
    with path.open('rb') as stream:
        raw = stream.read(MAX_RECIPE + 1)
    need(len(raw) <= MAX_RECIPE, 'recipe/pins file exceeds bound')
    return raw


def file_pin(path):
    with path.open('rb') as stream:
        return {'bytes': os.fstat(stream.fileno()).st_size, 'sha256': hash_fd(stream.fileno())}


def validate(raw, expected):
    """Validate the WHOLE signed recipe/pin/operation closure before any output mutation."""
    exact(expected, ('algorithm', 'base', 'target', 'recipe', 'pack'))
    need(expected['algorithm'] == ALGORITHM, 'algorithm unsupported')
    for key, low, high in [('base', 1, MAX_IMAGE), ('target', 1, MAX_IMAGE),
                           ('recipe', 1, MAX_RECIPE), ('pack', 0, MAX_PACK)]:
        pin_valid(expected[key], low, high)
    need(type(raw) is bytes and len(raw) == expected['recipe']['bytes']
         and hashlib.sha256(raw).hexdigest() == expected['recipe']['sha256'], 'recipe pin mismatch')
    recipe = parse(raw)
    exact(recipe, ('schema', 'algorithm', 'base', 'target', 'pack', 'ops'))
    need(type(recipe['schema']) is int and recipe['schema'] == 1
         and recipe['algorithm'] == ALGORITHM, 'recipe version unsupported')
    # Expected target must come from slot.json; recipe cannot choose a different target.
    for key in ('base', 'target', 'pack'):
        pin_valid(recipe[key], 0 if key == 'pack' else 1, MAX_PACK if key == 'pack' else MAX_IMAGE)
        need(recipe[key] == expected[key], key + ' header pin mismatch')
    need(type(recipe['ops']) is list and 0 < len(recipe['ops']) <= MAX_OPS, 'operation count invalid')
    position, copy_bytes, data_bytes = 0, 0, 0
    for op in recipe['ops']:
        exact(op, ('op', 'dst', 'offset', 'bytes'))
        need(op['op'] in ('COPY', 'DATA'), 'operation unsupported')
        need(all(type(op[key]) is int for key in ('dst', 'offset', 'bytes')), 'operation number invalid')
        need(op['dst'] == position and op['bytes'] > 0 and op['offset'] >= 0,
             'target operations not ascending contiguous')
        bound = expected['base' if op['op'] == 'COPY' else 'pack']['bytes']
        need(op['offset'] <= bound and op['bytes'] <= bound - op['offset'], 'source range outside pin')
        need(op['bytes'] <= expected['target']['bytes'] - position, 'target range outside pin')
        position += op['bytes']
        if op['op'] == 'COPY':
            copy_bytes += op['bytes']
        else:
            data_bytes += op['bytes']
    need(position == expected['target']['bytes'], 'target coverage incomplete')
    return recipe['ops'], copy_bytes, data_bytes


def stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def apply_recipe(raw, expected, seed_fd, pack_fd, output_fd):
    """All handles are supplied by the caller. No output write/truncate precedes validation
    of every op, every header pin, the full held seed SHA256 and the literal pack SHA256.
    Final on-disk output hash must equal the admitted slot.json target pin.
    """
    started = time.perf_counter()
    ops, reused, literals = validate(raw, expected)
    seed, pack, output = (os.fstat(fd) for fd in (seed_fd, pack_fd, output_fd))
    need(all(stat.S_ISREG(info.st_mode) for info in (seed, pack, output)), 'regular held files required')
    need(len({(info.st_dev, info.st_ino) for info in (seed, pack, output)}) == 3, 'input/output alias')
    need(seed.st_size == expected['base']['bytes'] and pack.st_size == expected['pack']['bytes'], 'held input size mismatch')
    need(output.st_size == 0, 'new empty staging output required')
    seed_started = time.perf_counter()
    need(hash_fd(seed_fd) == expected['base']['sha256'] and stamp(os.fstat(seed_fd)) == stamp(seed), 'held seed hash mismatch')
    seed_seconds = time.perf_counter() - seed_started
    need(hash_fd(pack_fd) == expected['pack']['sha256'] and stamp(os.fstat(pack_fd)) == stamp(pack), 'held pack hash mismatch')
    copy_started = time.perf_counter()
    for op in ops:
        source = seed_fd if op['op'] == 'COPY' else pack_fd
        done = 0
        while done < op['bytes']:
            data = os.pread(source, min(BUFFER, op['bytes'] - done), op['offset'] + done)
            need(data, 'source short read')
            view = memoryview(data)
            while view:
                count = os.pwrite(output_fd, view, op['dst'] + done)
                need(count > 0, 'output short write')
                done += count
                view = view[count:]
    os.ftruncate(output_fd, expected['target']['bytes'])
    os.fsync(output_fd)
    copy_sync_seconds = time.perf_counter() - copy_started
    final_started = time.perf_counter()
    need(os.fstat(output_fd).st_size == expected['target']['bytes']
         and hash_fd(output_fd) == expected['target']['sha256'], 'final target hash mismatch')
    final_hash_seconds = time.perf_counter() - final_started
    return {'algorithm': ALGORITHM, 'reused_bytes': reused, 'literal_bytes_written': literals,
            'output_sha256': expected['target']['sha256'], 'output_bytes': expected['target']['bytes'],
            'seed_hash_seconds': seed_seconds, 'copy_and_fsync_seconds': copy_sync_seconds,
            'final_hash_seconds': final_hash_seconds, 'total_seconds': time.perf_counter() - started}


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='op', required=True)
    make = sub.add_parser('generate')
    make.add_argument('--seed', required=True, type=Path)
    make.add_argument('--target', required=True, type=Path)
    make.add_argument('--scanner', required=True, type=Path)
    make.add_argument('--average', required=True, type=int)
    make.add_argument('--directory', required=True, type=Path)
    apply = sub.add_parser('apply')
    apply.add_argument('--seed', required=True, type=Path)
    apply.add_argument('--recipe', required=True, type=Path)
    apply.add_argument('--pack', required=True, type=Path)
    apply.add_argument('--pins', required=True, type=Path)
    apply.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    if args.op == 'generate':
        result = generate(args.seed, args.target, args.scanner, args.average, args.directory)
    else:
        raw, pins = bounded_file(args.recipe), parse(bounded_file(args.pins))
        fds = []
        try:
            for path, flags in ((args.seed, os.O_RDONLY), (args.pack, os.O_RDONLY),
                                (args.out, os.O_RDWR | os.O_CREAT | os.O_EXCL)):
                fds.append(os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600))
            result = apply_recipe(raw, pins, *fds)
        finally:
            for fd in fds:
                os.close(fd)
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
