"""Broker-owned retention and pins. No path or descriptor is returned to clients."""
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time

ID = re.compile(r'[0-9a-f]{32}\Z')
DEVICE_CAP = 512 * 1024 * 1024
FREE_RESERVE = 256 * 1024 * 1024
POSTER_MAX = 256 * 1024
COMMIT_RESERVE = 4096
CATALOG_MAX = 1024 * 1024
PIN_IDLE = 10.0
READ_MAX = 64 * 1024


class StorageError(ValueError):
    pass


def need(value, reason):
    if not value:
        raise StorageError(reason)


def ident(value):
    need(type(value) is str and ID.fullmatch(value), 'camera_id_invalid')
    return value


def dirsync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Catalog:
    def __init__(self, root, *, clock=time.monotonic, free=None):
        self.root = Path(root)
        self.clock = clock
        self.free = free or (lambda: os.statvfs(self.root).f_bavail * os.statvfs(self.root).f_frsize)
        self.lock = threading.RLock()
        self.pin_lock = threading.RLock()
        self.rows, self.reservations, self.pins = {}, {}, {}
        self.cleanup_debt = False
        self.seq = 0
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.root.lstat()
        need(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
             'camera_storage_unsafe')
        self.lockfd = os.open(self.root / '.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(self.lockfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self.lockfd)
            raise StorageError('camera_uncertain') from None
        try:
            for name in ('captures', 'pending'):
                (self.root / name).mkdir(mode=0o700, exist_ok=True)
                child = (self.root / name).lstat()
                need(stat.S_ISDIR(child.st_mode) and child.st_uid == os.geteuid()
                     and stat.S_IMODE(child.st_mode) == 0o700, 'camera_storage_unsafe')
            path = self.root / 'catalog.json'
            if path.exists():
                raw = self._read(path, CATALOG_MAX)
                try:
                    data = json.loads(raw)
                    need(type(data) is dict and set(data) == {'schema', 'seq', 'rows'} and data['schema'] == 1
                         and type(data['seq']) is int and data['seq'] >= 0 and type(data['rows']) is dict
                         and len(data['rows']) <= 4096, 'camera_catalog_invalid')
                    for key, row in data['rows'].items():
                        self._row(row)
                        need(key == row['installation'] + '.' + row['id'] and row['seq'] <= data['seq'], 'camera_catalog_invalid')
                    self.seq, self.rows = data['seq'], data['rows']
                except (ValueError, TypeError, KeyError):
                    self.close()
                    raise StorageError('camera_catalog_invalid') from None
        except BaseException:
            self.close()
            raise

    def _row(self, row):
        need(type(row) is dict and set(row) == {'installation', 'id', 'seq', 'bytes', 'poster_bytes',
             'clip_present', 'poster_present', 'tombstone', 'seconds', 'shorter', 'digest', 'grant_revision'}, 'camera_catalog_invalid')
        ident(row['installation']); ident(row['id'])
        need(type(row['seq']) is int and 0 < row['seq'] < 2 ** 53
             and type(row['bytes']) is int and 0 < row['bytes'] <= 24 * 1024 * 1024
             and type(row['poster_bytes']) is int and 0 <= row['poster_bytes'] <= POSTER_MAX
             and all(type(row[k]) is bool for k in ('clip_present', 'poster_present', 'tombstone', 'shorter'))
             and type(row['seconds']) in (int, float) and 0 < row['seconds'] <= 20, 'camera_catalog_invalid')
        need(type(row['digest']) is str and re.fullmatch(r'[0-9a-f]{64}', row['digest'])
             and type(row['grant_revision']) is int and 0 < row['grant_revision'] < 2 ** 53, 'camera_catalog_invalid')

    def _read(self, path, limit):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
                 and not stat.S_IMODE(info.st_mode) & 0o077 and info.st_size <= limit, 'camera_storage_unsafe')
            with os.fdopen(fd, 'rb', closefd=False) as inp:
                raw = inp.read(limit + 1)
            need(len(raw) <= limit, 'camera_storage_unsafe')
            return raw
        finally:
            os.close(fd)

    def _save(self):
        raw = json.dumps({'schema': 1, 'seq': self.seq, 'rows': self.rows}, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode()
        need(len(raw) <= CATALOG_MAX, 'camera_catalog_full')
        path = self.root / ('.catalog-' + secrets.token_hex(16) + '.part')
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            with os.fdopen(fd, 'wb', closefd=False) as out:
                out.write(raw); out.flush(); os.fsync(fd)
            os.replace(path, self.root / 'catalog.json')
            dirsync(self.root)
        finally:
            os.close(fd)
            path.unlink(missing_ok=True)

    def path(self, row, asset='clip'):
        ident(row['installation']); ident(row['id'])
        return self.root / 'captures' / row['installation'] / (row['id'] + ('.mp4' if asset == 'clip' else '.jpg'))

    def reconcile(self, cgroup_clean):
        """Only at startup, before any worker. Never delete partials with another process live."""
        need(cgroup_clean, 'camera_uncertain')
        with self.lock:
            intents = []
            for path in (self.root / 'pending').iterdir():
                need(re.fullmatch(r'[0-9a-f]{32}\.(?:mdat|mp4|jpg|commit)\.part', path.name)
                     and stat.S_ISREG(path.lstat().st_mode) and path.lstat().st_nlink == 1, 'camera_storage_uncertain')
                if path.name.endswith('.commit.part'):
                    try:
                        row = json.loads(self._read(path, COMMIT_RESERVE))
                        self._row(row)
                    except (ValueError, TypeError, KeyError):
                        raise StorageError('camera_storage_uncertain') from None
                    key = row['installation'] + '.' + row['id']
                    need(key not in self.rows or self.rows[key] == row, 'camera_storage_uncertain')
                    intents.append((key, row))
            for key, row in intents:
                complete = all(not row[flag] or self.path(row, asset).is_file()
                               for asset, flag in [('clip', 'clip_present'), ('poster', 'poster_present')])
                if complete:
                    for asset, flag, amount in [('clip', 'clip_present', 'bytes'), ('poster', 'poster_present', 'poster_bytes')]:
                        if row[flag]:
                            fd = os.open(self.path(row, asset), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
                            try:
                                info = os.fstat(fd)
                                need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
                                     and info.st_size == row[amount], 'camera_storage_uncertain')
                            finally:
                                os.close(fd)
                    if key not in self.rows:
                        need(row['seq'] > self.seq, 'camera_storage_uncertain')
                    self.rows[key] = row
                    self.seq = max(self.seq, row['seq'])
                else:
                    need(key not in self.rows, 'camera_storage_uncertain')
                    self._unlink(row)
            if intents:
                # Recovery publishes its catalog before removing the last durable commit intent.
                self._save()
            for path in (self.root / 'pending').iterdir():
                path.unlink()
            for path in self.root.glob('.catalog-*.part'):
                need(re.fullmatch(r'\.catalog-[0-9a-f]{32}\.part', path.name)
                     and stat.S_ISREG(path.lstat().st_mode), 'camera_storage_uncertain')
                path.unlink()
            known = set()
            for key, row in list(self.rows.items()):
                if row['tombstone']:
                    self._unlink(row)
                    del self.rows[key]
                    continue
                for asset, flag, amount in [('clip', 'clip_present', 'bytes'), ('poster', 'poster_present', 'poster_bytes')]:
                    if row[flag]:
                        path = self.path(row, asset)
                        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
                        try:
                            info = os.fstat(fd)
                            need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == row[amount],
                                 'camera_storage_uncertain')
                        finally:
                            os.close(fd)
                        known.add(path)
            # An unregistered published file is not silently discarded or made owner-visible.
            actual = set()
            for directory in (self.root / 'captures').iterdir():
                need(ID.fullmatch(directory.name) and stat.S_ISDIR(directory.lstat().st_mode), 'camera_storage_uncertain')
                actual.update(directory.iterdir())
            need(actual == known, 'camera_storage_uncertain')
            self._save()

    def _pinned(self, key, asset):
        with self.pin_lock:
            return any(p['key'] == key and p['asset'] == asset for p in self.pins.values())

    def _row_pinned(self, key):
        with self.pin_lock:
            return any(p['key'] == key for p in self.pins.values())

    def _charged(self, key, row):
        return (row['bytes'] if row['clip_present'] or self._pinned(key, 'clip') else 0) + (
            row['poster_bytes'] if row['poster_present'] or self._pinned(key, 'poster') else 0)

    def usage(self, installation=None):
        return sum(self._charged(k, r) for k, r in self.rows.items() if installation is None or r['installation'] == installation) + sum(
            v['bytes'] for v in self.reservations.values() if installation is None or v['installation'] == installation)

    def _unlink(self, row):
        for asset, flag in [('clip', 'clip_present'), ('poster', 'poster_present')]:
            if row[flag]:
                self.path(row, asset).unlink(missing_ok=True)
                row[flag] = False

    def _evict(self, key):
        row = self.rows[key]
        row['tombstone'] = True
        self._unlink(row)
        if not self._charged(key, row):
            del self.rows[key]

    def reserve(self, session, installation, limits):
        ident(session); ident(installation)
        amount = limits['captureBytesMax'] * 2 + POSTER_MAX + COMMIT_RESERVE
        with self.lock:
            need(session not in self.reservations, 'capture_already_reserved')
            ordered = sorted(self.rows, key=lambda k: self.rows[k]['seq'])
            def count():
                return sum(r['installation'] == installation and not r['tombstone'] for r in self.rows.values())
            # Count roll-off may tombstone a pinned clip; it does not claim those bytes were freed.
            for key in ordered:
                if count() < limits['clipsMax']:
                    break
                if key in self.rows and self.rows[key]['installation'] == installation and not self.rows[key]['tombstone']:
                    self._evict(key)
            for key in ordered:
                per_install = self.usage(installation) + amount > limits['capturesMB'] * 1024 * 1024
                if not per_install and self.usage() + amount <= DEVICE_CAP and self.free() - amount >= FREE_RESERVE:
                    break
                if key in self.rows and not self.rows[key]['tombstone'] and (not per_install or self.rows[key]['installation'] == installation) \
                        and not self._row_pinned(key):
                    self._evict(key)
            self._save()
            need(count() < limits['clipsMax'] and self.usage(installation) + amount <= limits['capturesMB'] * 1024 * 1024
                 and self.usage() + amount <= DEVICE_CAP
                 and self.free() - sum(r['bytes'] for r in self.reservations.values()) - amount >= FREE_RESERVE,
                 'capture_no_space')
            self.reservations[session] = {'installation': installation, 'bytes': amount}
            return amount

    def release(self, session):
        with self.lock:
            self.reservations.pop(session, None)

    def publish(self, session, capture_id, part, poster, *, seconds, shorter, digest, grant_revision):
        ident(capture_id)
        with self.lock:
            reservation = self.reservations.get(session)
            need(reservation is not None, 'capture_reservation_gone')
            installation = reservation['installation']
            folder = self.root / 'captures' / installation
            folder.mkdir(mode=0o700, exist_ok=True)
            need(stat.S_ISDIR(folder.lstat().st_mode), 'camera_storage_unsafe')
            size = Path(part).stat().st_size
            psize = Path(poster).stat().st_size if poster is not None and Path(poster).exists() else 0
            need(0 < size and size * 2 + psize <= reservation['bytes'] and psize <= POSTER_MAX, 'capture_reservation_exceeded')
            self.seq += 1
            row = {'installation': installation, 'id': capture_id, 'seq': self.seq, 'bytes': size,
                   'poster_bytes': psize, 'clip_present': True, 'poster_present': psize > 0,
                   'tombstone': False, 'seconds': seconds, 'shorter': bool(shorter), 'digest': digest,
                   'grant_revision': grant_revision}
            self._row(row)
            journal = self.root / 'pending' / (session + '.commit.part')
            raw = json.dumps(row, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
            need(len(raw) <= COMMIT_RESERVE, 'camera_catalog_invalid')
            fd = os.open(journal, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            try:
                with os.fdopen(fd, 'wb', closefd=False) as out:
                    out.write(raw); out.flush(); os.fsync(fd)
            finally:
                os.close(fd)
            dirsync(journal.parent)
            # Publishing files then catalog is deliberate: a crash in between is uncertain on
            # restart, never an silently adopted clip. No owner success is returned before save.
            key = installation + '.' + capture_id
            need(key not in self.rows and not self.path(row).exists(), 'capture_exists')
            try:
                os.rename(part, self.path(row))
                if psize:
                    os.rename(poster, self.path(row, 'poster'))
                dirsync(folder)
                self.rows[key] = row
                self._save()
            except BaseException:
                self.rows.pop(key, None)
                self.path(row).unlink(missing_ok=True)
                self.path(row, 'poster').unlink(missing_ok=True)
                journal.unlink(missing_ok=True)
                raise
            try:
                journal.unlink()
                dirsync(journal.parent)
            except OSError:
                # Clip/catalog are already durable. Expose bounded cleanup debt, not a false
                # failed capture; startup can reconcile an identical remaining commit intent.
                self.cleanup_debt = True
            self.reservations.pop(session, None)
            return dict(row)

    def list(self, installation):
        ident(installation)
        with self.lock:
            return [dict(r) for r in sorted(self.rows.values(), key=lambda r: r['seq'], reverse=True)
                    if r['installation'] == installation and not r['tombstone']]

    def pin_open(self, installation, capture_id, owner, asset='clip'):
        ident(installation); ident(capture_id)
        need(asset in ('clip', 'poster'), 'camera_asset_invalid')
        with self.lock:
            self.expire()
            key = installation + '.' + capture_id
            row = self.rows.get(key)
            need(row is not None and not row['tombstone'] and row[asset + '_present'], 'capture_not_found')
            fd = os.open(self.path(row, asset), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            info = os.fstat(fd)
            size = row['bytes'] if asset == 'clip' else row['poster_bytes']
            if not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == size):
                os.close(fd)
                raise StorageError('capture_changed')
            with self.pin_lock:
                if not (len(self.pins) < 4 and sum(p['installation'] == installation for p in self.pins.values()) < 2):
                    os.close(fd)
                    raise StorageError('pin_busy')
                token = secrets.token_hex(16)
                self.pins[token] = {'installation': installation, 'key': key, 'asset': asset, 'owner': owner,
                                    'fd': fd, 'bytes': size, 'expiry': self.clock() + PIN_IDLE, 'readers': 0, 'closed': False,
                                    'digest': row['digest'], 'grant_revision': row['grant_revision'], 'denied': False}
                return {'pin': token, 'bytes': size, 'asset': asset}

    def _close_pin(self, token):
        pin = self.pins.get(token)
        if pin is None:
            return
        pin['closed'] = True
        if pin['readers']:
            return  # still charged until that broker-owned read returns
        os.close(pin['fd'])
        key = pin['key']
        del self.pins[token]
        # A now-uncharged tombstone can remain in the catalog until the next metadata
        # transaction/startup. Pin expiry never waits for that transaction's disk lock.

    def _expire_locked(self):
        for token, pin in list(self.pins.items()):
            if self.clock() >= pin['expiry']:
                self._close_pin(token)

    def expire(self):
        with self.pin_lock:
            self._expire_locked()

    def pin_close(self, token):
        ident(token)
        with self.pin_lock:
            self._close_pin(token)

    def close_pins(self, installation=None):
        with self.pin_lock:
            for token, pin in list(self.pins.items()):
                if installation is None or pin['installation'] == installation:
                    self._close_pin(token)

    def read(self, token, owner, offset, length):
        ident(token)
        need(type(offset) is int and offset >= 0 and type(length) is int and 0 < length <= READ_MAX, 'read_range_invalid')
        with self.pin_lock:
            pin = self.pins.get(token)
            need(pin is not None, 'pin_expired')
            if pin['denied']:
                raise StorageError('pin_expired')
            if pin['closed'] or self.clock() >= pin['expiry']:
                self._close_pin(token)
                raise StorageError('pin_expired')
            need(pin['owner'] == owner and offset <= pin['bytes'], 'pin_owner_invalid')
            pin['expiry'] = self.clock() + PIN_IDLE
            pin['readers'] += 1
            fd, amount = pin['fd'], min(length, pin['bytes'] - offset)
        try:
            data = os.pread(fd, amount, offset)
            need(len(data) == amount, 'capture_changed')
        finally:
            with self.pin_lock:
                pin['readers'] -= 1
                should_close = pin['closed'] or self.clock() >= pin['expiry']
                closed = should_close or pin['denied']
                if should_close:
                    self._close_pin(token)
        need(not closed, 'pin_expired')
        return data

    def erase(self, installation, capture_id=None):
        ident(installation)
        if capture_id is not None:
            ident(capture_id)
        with self.lock:
            keys = [k for k, r in self.rows.items() if r['installation'] == installation
                    and (capture_id is None or r['id'] == capture_id)]
            with self.pin_lock:
                for token, pin in list(self.pins.items()):
                    if pin['key'] in keys:
                        self._close_pin(token)
            for key in keys:
                self._evict(key)
            self._save()

    def close(self):
        with self.lock:
            self.close_pins()
            if self.lockfd is not None:
                os.close(self.lockfd)
                self.lockfd = None
