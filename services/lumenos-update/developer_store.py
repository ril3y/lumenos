"""Protected developer settings, with fixed paths and atomic root-owned writes.

The adapter must also hold the shared update mutation lock and refuse a pending
trial before save(). This store supplies file custody and revision checks only.
Tests inject a held synthetic filesystem root and its owner; production uses /.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
import secrets
import stat

PARTS = ('etc', 'lumenos')
NAME = 'developer.json'
LOCK = '.developer.lock'


class StoreError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise StoreError(message)


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def identity(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


def component(name):
    require(type(name) is str and name not in ('', '.', '..')
            and not any(c in name for c in ('/', '\\', '\x00')), 'invalid settings path component')


def document(policy):
    components = {}
    for name, endpoint in zip(('ui', 'os'), policy.endpoints):
        components[name] = None if endpoint is None else {
            'url': endpoint.url, 'key': endpoint.key.text,
            'ca': {'pem': endpoint.ca.pem, 'sha256': endpoint.ca.sha256}}
    return {'schema': 1, 'enabled': policy.enabled, 'revision': policy.revision,
            'components': components}


@dataclass(frozen=True)
class Snapshot:
    policy: object
    raw_sha256: object


class Store:
    def __init__(self, policy_module, *, base=None, owner=0):
        self.policy = policy_module
        self.owner = owner
        self.base = os.open('/', os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC) if base is None else os.dup(base)
        try:
            self._directory(os.fstat(self.base))
        except BaseException:
            os.close(self.base)
            raise

    def close(self):
        if self.base is not None:
            os.close(self.base)
            self.base = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _directory(self, info):
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == self.owner
                and not info.st_mode & 0o022, 'developer settings directory is unsafe')

    def _file(self, info):
        require(stat.S_ISREG(info.st_mode) and info.st_uid == self.owner
                and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600,
                'developer settings file must be a private owned single-link regular file')

    @contextmanager
    def _walk(self, create=False, parts=PARTS):
        require(type(parts) is tuple and 0 < len(parts) <= 8, 'invalid settings directory chain')
        for name in parts:
            component(name)
        require(self.base is not None, 'developer settings store is closed')
        opened, before = [], []
        self._directory(os.fstat(self.base))
        try:
            for index, name in enumerate(parts):
                parent = opened[-1] if opened else self.base
                flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
                flags |= os.O_RDONLY if index == len(parts) - 1 else os.O_PATH
                try:
                    child = os.open(name, flags, dir_fd=parent)
                except FileNotFoundError:
                    if create and index == len(parts) - 1:
                        os.mkdir(name, 0o700, dir_fd=parent)
                        child = os.open(name, flags, dir_fd=parent)
                        os.fsync(child)
                        parent_sync = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC,
                                              dir_fd=parent)
                        try:
                            os.fsync(parent_sync)
                        finally:
                            os.close(parent_sync)
                    else:
                        yield None
                        return
                except OSError as exc:
                    raise StoreError('developer settings path cannot be opened safely') from exc
                opened.append(child)
                info = os.fstat(child)
                self._directory(info)
                before.append(identity(info))
            yield opened[-1]
            parent = self.base
            for index, name in enumerate(parts):
                current = os.open(name, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                  dir_fd=parent)
                try:
                    info = os.fstat(current)
                    self._directory(info)
                    require(identity(info) == before[index] == identity(os.fstat(opened[index])),
                            'developer settings directory changed')
                finally:
                    os.close(current)
                parent = opened[index]
        finally:
            for fd in reversed(opened):
                os.close(fd)

    def _read(self, directory, name=NAME, limit=None, private=True):
        component(name)
        limit = self.policy.MAX_POLICY if limit is None else limit
        require(type(limit) is int and 0 < limit <= 128 * 1024, 'invalid settings read bound')
        try:
            pin = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
        except FileNotFoundError:
            return None
        try:
            before = os.fstat(pin)
            if private: self._file(before)
            else:
                require(stat.S_ISREG(before.st_mode) and before.st_uid == self.owner
                        and before.st_nlink == 1 and stat.S_IMODE(before.st_mode) in (0o600, 0o644),
                        'developer public metadata file is unsafe')
            require(0 < before.st_size <= limit, 'developer settings size is invalid')
            reader = os.open('/proc/self/fd/' + str(pin), os.O_RDONLY | os.O_CLOEXEC)
            try:
                require(stamp(os.fstat(reader)) == stamp(before), 'developer settings changed at reopen')
                chunks, total = [], 0
                while total <= before.st_size:
                    data = os.read(reader, min(4096, before.st_size + 1 - total))
                    if not data:
                        break
                    chunks.append(data)
                    total += len(data)
                require(total == before.st_size, 'developer settings length changed')
                require(stamp(os.fstat(reader)) == stamp(before), 'developer settings changed while read')
            finally:
                os.close(reader)
            now = os.stat(name, dir_fd=directory, follow_symlinks=False)
            require(stamp(now) == stamp(before) == stamp(os.fstat(pin)),
                    'developer settings publication changed')
            return b''.join(chunks)
        finally:
            os.close(pin)

    def _snapshot(self, raw, reserved, validate_dormant=True):
        if raw is None:
            return Snapshot(self.policy.off(), None)
        return Snapshot(self.policy.parse_policy(raw, reserved, validate_dormant=validate_dormant), hashlib.sha256(raw).hexdigest())

    def load(self, reserved=(), *, validate_dormant=True):
        with self._walk() as directory:
            raw = None if directory is None else self._read(directory)
        return self._snapshot(raw, reserved, validate_dormant)

    def check(self, expected, reserved=(), *, validate_dormant=True):
        current = self.load(reserved, validate_dormant=validate_dormant)
        require(current == expected, 'developer policy changed during the update')

    @contextmanager
    def _lock(self, directory):
        try:
            file = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                           0o600, dir_fd=directory)
            os.fchmod(file, 0o600)
        except FileExistsError:
            pin = os.open(LOCK, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
            try:
                before = os.fstat(pin)
                self._file(before)
                file = os.open('/proc/self/fd/' + str(pin), os.O_RDWR | os.O_CLOEXEC)
                if stamp(os.fstat(file)) != stamp(before):
                    os.close(file)
                    raise StoreError('developer settings lock changed')
            finally:
                os.close(pin)
        try:
            self._file(os.fstat(file))
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise StoreError('developer settings are busy') from exc
            require(identity(os.stat(LOCK, dir_fd=directory, follow_symlinks=False))
                    == identity(os.fstat(file)), 'developer settings lock publication changed')
            yield
        finally:
            os.close(file)

    def _publish(self, directory, raw, destination=NAME, limit=None, mode=0o600):
        component(destination)
        require(mode in (0o600, 0o644), 'invalid settings publication mode')
        limit = self.policy.MAX_POLICY if limit is None else limit
        require(type(limit) is int and 0 < limit <= 128 * 1024
                and type(raw) is bytes and 0 < len(raw) <= limit, 'invalid settings write bound')
        name = '.developer-' + secrets.token_hex(16) + '.tmp'
        file = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                       0o600, dir_fd=directory)
        published = False
        try:
            os.fchmod(file, 0o600)
            view = memoryview(raw)
            while view:
                count = os.write(file, view)
                require(count > 0, 'developer settings short write')
                view = view[count:]
            os.fchmod(file, mode)
            os.fsync(file)
            require(stamp(os.stat(name, dir_fd=directory, follow_symlinks=False)) == stamp(os.fstat(file)),
                    'developer temporary settings were replaced')
            os.replace(name, destination, src_dir_fd=directory, dst_dir_fd=directory)
            published = True
            os.fsync(directory)
            require(self._read(directory, destination, limit, private=mode == 0o600) == raw, 'developer settings readback differs')
        finally:
            if not published:
                try:
                    if identity(os.stat(name, dir_fd=directory, follow_symlinks=False)) == identity(os.fstat(file)):
                        os.unlink(name, dir_fd=directory)
                except FileNotFoundError:
                    pass
            os.close(file)

    def save(self, desired, expected_revision, reserved=()):
        """Caller holds the global mutation lock and has ruled out a pending trial.

        Invalid proposals are rejected before any directory creation. A redundant
        save is idempotent. Stored revision is computed here, never chosen by UI.
        """
        self.policy.exact(desired, ('enabled', 'components'), 'developer settings request')
        self.policy.integer(expected_revision, 0, 'expected developer revision')
        proposal = dict(desired, schema=1, revision=1)
        self.policy.parse_policy(json.dumps(proposal).encode(), reserved)
        with self._walk(create=True) as directory:
            require(directory is not None, 'developer settings parent is missing')
            with self._lock(directory):
                current = self._snapshot(self._read(directory), reserved, validate_dormant=False)
                require(current.policy.revision == expected_revision, 'developer settings revision conflict')
                proposal['revision'] = current.policy.revision + 1
                new = self.policy.parse_policy(json.dumps(proposal).encode(), reserved)
                if (new.enabled, new.endpoints) == (current.policy.enabled, current.policy.endpoints):
                    return current
                raw = (json.dumps(document(new), sort_keys=True, indent=2) + '\n').encode()
                require(len(raw) <= self.policy.MAX_POLICY, 'developer settings size exceeds budget')
                self._publish(directory, raw)
                return self._snapshot(raw, reserved)
