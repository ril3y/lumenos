#!/usr/bin/python3
"""One network edit from lumenos-control. The path and every other field are fixed."""
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import socket
import stat
import struct
import time


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P = load('networks_policy')
S = load('service_policy')
DIRECTORY = Path('/etc/lumenos')
CONFIG = 'control.json'
LIMIT = 1024
MAX_CONFIG = 65536


def decode(raw):
    if len(raw) > LIMIT or not raw.endswith(b'\n') or raw.count(b'\n') != 1:
        raise ValueError('networks_invalid')
    try:
        raw.decode('utf-8')  # refuse JSON encoding autodetection
        value = S.parse(raw, LIMIT)
    except (S.ServiceError, UnicodeError):
        raise ValueError('networks_invalid') from None
    if (type(value) is not dict or set(value) != {'op', 'network', 'peer', 'revision'}
            or not all(type(v) is str for v in value.values())
            or not re.fullmatch('[0-9a-f]{64}', value['revision']) or value['op'] not in ('add', 'remove')):
        raise ValueError('networks_invalid')
    return value


def identity(directory):
    s = os.stat(CONFIG, dir_fd=directory, follow_symlinks=False)
    return s.st_dev, s.st_ino, s.st_ctime_ns, s.st_mtime_ns, s.st_size


def replace(directory, original, data, destination):
    name = '.control-' + secrets.token_hex(16)
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(fd, 0o644)
            os.fsync(fd)
        if identity(directory) != original:
            raise ValueError('networks_stale')
        os.replace(name, destination, src_dir_fd=directory, dst_dir_fd=directory)
    except BaseException:
        os.unlink(name, dir_fd=directory)
        raise
    os.fsync(directory)


def edit(directory, value, owner=0):
    """Serialize cooperating writers. Refuse a changed inode even when bytes match."""
    lock = os.open('.control-networks.lock', os.O_RDWR | os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW,
                   0o600, dir_fd=directory)
    try:
        s = os.fstat(lock)
        S.require(stat.S_ISREG(s.st_mode) and s.st_uid == owner and s.st_nlink == 1
                  and stat.S_IMODE(s.st_mode) == 0o600, 'lock_invalid')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original = identity(directory)
        info = os.stat(CONFIG, dir_fd=directory, follow_symlinks=False)
        if stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) != 0o644:
            raise ValueError('networks_mode')
        raw = S.read_at(directory, CONFIG, owner, MAX_CONFIG, mode=0o644)
        if hashlib.sha256(raw).hexdigest() != value['revision']:
            raise ValueError('networks_stale')
        cfg = S.parse(raw, MAX_CONFIG)
        P.CONFIG.validate(cfg)
        cfg['networks'] = P.plan(cfg['networks'], value['op'], value['network'], value['peer'], cfg['bind'])
        P.CONFIG.validate(cfg)
        data = (json.dumps(cfg, sort_keys=True, indent=2) + '\n').encode()
        S.require(len(data) <= MAX_CONFIG, 'config_too_large')
        # Make the exact old bytes durable before replacing the live name.
        replace(directory, original, raw, CONFIG + '.previous')
        replace(directory, original, data, CONFIG)
    finally:
        os.close(lock)


def apply(value):
    directory = S.directory(DIRECTORY)
    try:
        edit(directory, value)
    finally:
        os.close(directory)


def serve(conn):
    try:
        uid = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        S.require(uid == pwd.getpwnam('lumenos-control').pw_uid, 'peer_refused')
        deadline = time.monotonic() + 5
        raw = b''
        while b'\n' not in raw and len(raw) <= LIMIT:
            remaining = deadline - time.monotonic()
            S.require(remaining > 0, 'timeout')
            conn.settimeout(remaining)
            block = conn.recv(LIMIT + 1 - len(raw))
            if not block:
                break
            raw += block
        apply(decode(raw))
        return {'ok': True}
    except (OSError, KeyError, S.ServiceError, ValueError, RecursionError) as exc:
        if isinstance(exc, BlockingIOError):
            return {'ok': False, 'error': 'networks_stale'}
        known = ('networks_home', 'networks_mode', 'networks_invalid', 'networks_duplicate', 'networks_missing', 'networks_current',
                 'networks_limit', 'networks_stale')
        return {'ok': False, 'error': str(exc) if str(exc) in known else 'networks_unavailable'}


if __name__ == '__main__':
    with socket.socket(fileno=0) as connection:
        reply = serve(connection)
        connection.settimeout(2)
        connection.sendall((json.dumps(reply) + '\n').encode())
