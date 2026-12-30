"""Bounded exact-image COPY/DATA reconstruction; full signed slot pins remain authoritative."""
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat

ALGORITHM = 'exact-base-recipe-v1'
MAX_RECIPE = 8 * 1024 * 1024
MAX_PACK = 64 * 1024 * 1024
MAX_OPS = 65536
MAX_IMAGE = 4 * 1024 ** 3  # unchanged production MAX_FILE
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
    # Bound parser allocation BEFORE json.loads: 65k canonical operations fit, but
    # millions of empty objects/scalars in an 8-MiB input must never expand first.
    quoted = escaped = False
    depth = objects = tokens = 0
    for byte in raw:
        if quoted:
            if escaped: escaped = False
            elif byte == 92: escaped = True
            elif byte == 34: quoted = False
            continue
        if byte == 34: quoted = True
        elif byte in (123, 91):
            depth += 1; tokens += 1
            objects += byte == 123
            need(depth <= 8 and objects <= MAX_OPS + 8, 'recipe structure exceeds bound')
        elif byte in (125, 93): depth -= 1
        elif byte in (44, 58): tokens += 1
        need(tokens <= MAX_OPS * 9 + 128, 'recipe token count exceeds bound')
    try:
        def integer(text):
            need(len(text) <= 11, 'recipe integer exceeds bound')
            return int(text)
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique, parse_int=integer,
                           parse_float=reject_number, parse_constant=reject_number)
        need(raw == canonical(value), 'recipe is not canonical UTF-8 JSON')
        return value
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


def apply_recipe(raw, expected, seed_fd, pack_fd, output_fd, progress=None, check=None):
    """All handles are supplied by the caller. No output write/truncate precedes validation
    of every op, every header pin, the full held seed SHA256 and the literal pack SHA256.
    Final on-disk output hash must equal the admitted slot.json target pin.
    """
    ops, reused, literals = validate(raw, expected)
    seed, pack, output = (os.fstat(fd) for fd in (seed_fd, pack_fd, output_fd))
    need(all(stat.S_ISREG(info.st_mode) for info in (seed, pack, output)), 'regular held files required')
    need(len({(info.st_dev, info.st_ino) for info in (seed, pack, output)}) == 3, 'input/output alias')
    need(seed.st_size == expected['base']['bytes'] and pack.st_size == expected['pack']['bytes'], 'held input size mismatch')
    need(output.st_size == 0, 'new empty staging output required')
    need(hash_fd(seed_fd) == expected['base']['sha256'] and stamp(os.fstat(seed_fd)) == stamp(seed), 'held seed hash mismatch')
    need(hash_fd(pack_fd) == expected['pack']['sha256'] and stamp(os.fstat(pack_fd)) == stamp(pack), 'held pack hash mismatch')
    for op in ops:
        if check is not None: check()
        source = seed_fd if op['op'] == 'COPY' else pack_fd
        done = 0
        while done < op['bytes']:
            if check is not None: check()
            data = os.pread(source, min(BUFFER, op['bytes'] - done), op['offset'] + done)
            need(data, 'source short read')
            view = memoryview(data)
            while view:
                count = os.pwrite(output_fd, view, op['dst'] + done)
                if count <= 0: raise OSError(errno.EIO, 'output short write')
                done += count
                view = view[count:]
                if progress is not None: progress(count if op['op'] == 'COPY' else 0)
    need(stamp(os.fstat(seed_fd)) == stamp(seed) and stamp(os.fstat(pack_fd)) == stamp(pack),
         'held input changed during copy')
    os.fsync(output_fd)
    need(os.fstat(output_fd).st_size == expected['target']['bytes']
         and hash_fd(output_fd) == expected['target']['sha256'], 'final target hash mismatch')
    return {'reused_bytes': reused, 'literal_bytes_written': literals,
            'output_sha256': expected['target']['sha256'], 'output_bytes': expected['target']['bytes']}


def reference(row, suffix):
    exact(row, ('file', 'bytes', 'sha256'))
    pin_valid({k: row[k] for k in ('bytes', 'sha256')}, 0 if suffix == 'literal.pack' else 1,
              MAX_PACK if suffix == 'literal.pack' else MAX_RECIPE)
    need(type(row['file']) is str and re.fullmatch(r'root\.img\.from-[0-9a-f]{64}\.' + re.escape(suffix), row['file']),
         'delta filename invalid')


def offer(value):
    exact(value, ('schema', 'algorithm', 'file', 'bases'))
    need(type(value['schema']) is int and value['schema'] == 1
         and value['algorithm'] == ALGORITHM and value['file'] == 'root.img', 'delta offer unsupported')
    need(type(value['bases']) is list and 1 <= len(value['bases']) <= 3, 'delta base count invalid')
    seen = set()
    for base in value['bases']:
        exact(base, ('bytes', 'sha256', 'recipe', 'pack'))
        pin_valid({k: base[k] for k in ('bytes', 'sha256')}, 1, MAX_IMAGE)
        need(base['sha256'] not in seen, 'duplicate delta base')
        seen.add(base['sha256'])
        for name, suffix in (('recipe', 'recipe.json'), ('pack', 'literal.pack')):
            reference(base[name], suffix)
            need(base[name]['file'] == 'root.img.from-' + base['sha256'] + '.' + suffix,
                 'delta filename differs from base')
    return value


def copy_identical(seed_fd, output_fd, expected, progress=None, check=None):
    """An optional local copy; input/hash mismatch is data refusal, I/O errors escape."""
    pin_valid(expected, 1, MAX_IMAGE)
    seed, output = os.fstat(seed_fd), os.fstat(output_fd)
    need(stat.S_ISREG(seed.st_mode) and stat.S_ISREG(output.st_mode)
         and (seed.st_dev, seed.st_ino) != (output.st_dev, output.st_ino)
         and output.st_size == 0, 'new distinct regular output required')
    need(seed.st_size == expected['bytes'] and hash_fd(seed_fd) == expected['sha256']
         and stamp(os.fstat(seed_fd)) == stamp(seed), 'local source differs')
    offset = 0
    while offset < expected['bytes']:
        if check is not None: check()
        data = os.pread(seed_fd, min(BUFFER, expected['bytes'] - offset), offset)
        need(data, 'local source short read')
        view = memoryview(data)
        while view:
            n = os.pwrite(output_fd, view, offset)
            if n <= 0: raise OSError(errno.EIO, 'local output short write')
            offset += n; view = view[n:]
            if progress is not None: progress(n)
    os.fsync(output_fd)
    need(stamp(os.fstat(seed_fd)) == stamp(seed) and os.fstat(output_fd).st_size == expected['bytes']
         and hash_fd(output_fd) == expected['sha256'], 'local result differs')
