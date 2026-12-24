"""Data-collection spool (used only while collect mode holds a protected indicator lease,
or by the root-run lumenos-wakeword-data tool, which needs the same lease to record).

Layout under the spool root (mode 0700; root and the service user only):
  unreviewed/       2 s clips around each trigger, saved by the daemon in collection mode
  positive/         reviewed real "hey lumen" (or recorded with `lumenos-wakeword-data record`)
  false_triggers/   reviewed clips that fired on something else
  background/       room audio recorded with `lumenos-wakeword-data background` (consent required)

The spool lives in a directory the (unprivileged) service can write, and root tools operate
on it, so every operation walks from a trusted root with held directory descriptors and
O_NOFOLLOW: a symlinked spool, category or clip, a FIFO or any other special file is refused
(SpoolError) before anything is written, renamed, chowned or deleted. Nothing can act
outside the spool. Files are 16 kHz mono 16-bit WAV, mode 0600. Nothing is uploaded.
"""
import errno
import os
import re
import stat
import time
from pathlib import Path

from .audio import wav_bytes

CATEGORIES = ('unreviewed', 'positive', 'false_triggers', 'background')
NAME = re.compile(r'[0-9]{8}T[0-9]{6}Z-[a-z0-9_-]{1,48}\.wav\Z')
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class SpoolFull(Exception):
    pass


class SpoolError(Exception):
    """Unsafe or unusable spool path (symlink, special file, replaced component)."""


class _Dirs:
    """Held descriptors for the spool root and its parent; closes on exit."""

    def __init__(self, spool, create=False):
        self.spool, self.create = spool, create
        self.fds = []

    def __enter__(self):
        self.parent, self.root = self.spool._open_root(self.create, self.fds)
        return self

    def cat(self, name, create=False):
        if name not in CATEGORIES:
            raise ValueError('unknown spool category')
        if create:
            try:
                os.mkdir(name, 0o700, dir_fd=self.root)
            except FileExistsError:
                pass
        fd = _open_dir(name, self.root)
        self.fds.append(fd)
        return fd

    def __exit__(self, *exc):
        for fd in self.fds:
            os.close(fd)


def _open_dir(name, dir_fd):
    try:
        fd = os.open(name, DIR_FLAGS, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
            raise SpoolError('%s is not a real directory (symlink or special file refused)' % name) from None
        raise
    if not stat.S_ISDIR(os.fstat(fd).st_mode):
        os.close(fd)
        raise SpoolError('%s is not a directory' % name)
    return fd


def _regular(name, dir_fd):
    """lstat-style check of one entry; returns its stat or raises SpoolError."""
    st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise SpoolError('%s is not a regular single-link file' % name)
    return st


class Spool:
    def __init__(self, root, max_files, max_bytes, trusted_root='/'):
        self.root = Path(root)
        self.max_files, self.max_bytes = max_files, max_bytes
        self.trusted = Path(trusted_root)
        rel = self.root.relative_to(self.trusted)          # ValueError if outside
        if not rel.parts or any(p in ('.', '..') for p in rel.parts):
            raise ValueError('spool must be a directory below %s' % trusted_root)
        self.parts = rel.parts

    def _open_root(self, create, fds):
        """Walk from the trusted root with O_NOFOLLOW at every component."""
        fd = os.open(str(self.trusted), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        fds.append(fd)
        parent = fd
        for i, part in enumerate(self.parts):
            if create and i == len(self.parts) - 1:
                old = os.umask(0o077)
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                finally:
                    os.umask(old)
            parent = fd
            fd = _open_dir(part, fd)
            fds.append(fd)
        return parent, fd

    def ensure(self):
        with _Dirs(self, create=True) as d:
            for cat in CATEGORIES:
                d.cat(cat, create=True)
            if os.geteuid() == 0:
                # Run by root (lumenos-wakeword-data): keep everything owned like the verified,
                # held parent (the service's StateDirectory) so the daemon can still save clips.
                owner = os.fstat(d.parent)
                os.fchown(d.root, owner.st_uid, owner.st_gid)
                for cat in CATEGORIES:
                    os.chown(cat, owner.st_uid, owner.st_gid, dir_fd=d.root, follow_symlinks=False)

    def _scan(self, fd):
        """(regular .wav entries, special entries) of one category directory."""
        clips, special = [], []
        with os.scandir(fd) as entries:
            for entry in entries:
                if entry.name.startswith('.'):
                    continue
                if entry.is_file(follow_symlinks=False) and entry.name.endswith('.wav'):
                    clips.append((entry.name, entry.stat(follow_symlinks=False)))
                else:
                    special.append(entry.name)
        return clips, special

    def usage(self):
        files = size = 0
        with _Dirs(self) as d:
            for cat in CATEGORIES:
                try:
                    fd = d.cat(cat)
                except FileNotFoundError:
                    continue
                clips, _ = self._scan(fd)
                files += len(clips)
                size += sum(st.st_size for _, st in clips)
        return files, size

    def save(self, category, samples, tag):
        if category not in CATEGORIES:
            raise ValueError('unknown spool category')
        data = wav_bytes(samples)
        try:
            files, size = self.usage()
            if files + 1 > self.max_files or size + len(data) > self.max_bytes:
                raise SpoolFull('spool limit reached (%d files, %d bytes)' % (files, size))
            stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
            tag = re.sub(r'[^a-z0-9_-]', '-', tag.lower())[:40] or 'clip'
            with _Dirs(self) as d:
                fd = d.cat(category)
                for n in range(1000):
                    name = '%s-%s%s.wav' % (stamp, tag, '' if n == 0 else '-%d' % n)
                    try:
                        os.stat(name, dir_fd=fd, follow_symlinks=False)
                    except FileNotFoundError:
                        break
                tmp = '.' + name + '.tmp'
                out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=fd)
                try:
                    view = memoryview(data)
                    while view:
                        view = view[os.write(out, view):]
                    os.fsync(out)
                finally:
                    os.close(out)
                os.rename(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
            return self.root / category / name
        finally:
            data[:] = bytes(len(data))

    def label(self, name, category):
        """Move one unreviewed clip into a reviewed category ('delete' removes it)."""
        if not NAME.fullmatch(name):
            raise ValueError('not a spool clip name')
        if category not in ('positive', 'false_triggers', 'delete'):
            raise ValueError('label must be positive, false_triggers or delete')
        with _Dirs(self) as d:
            src = d.cat('unreviewed')
            _regular(name, src)
            if category == 'delete':
                os.unlink(name, dir_fd=src)
                return None
            dst = d.cat(category)
            try:
                os.stat(name, dir_fd=dst, follow_symlinks=False)
                raise SpoolError('%s already exists in %s' % (name, category))
            except FileNotFoundError:
                pass
            os.rename(name, name, src_dir_fd=src, dst_dir_fd=dst)
        return self.root / category / name

    def listing(self):
        out = {}
        try:
            with _Dirs(self) as d:
                for cat in CATEGORIES:
                    try:
                        clips, _ = self._scan(d.cat(cat))
                    except FileNotFoundError:
                        clips = []
                    out[cat] = sorted(name for name, _ in clips if NAME.fullmatch(name))
        except FileNotFoundError:
            out = {cat: [] for cat in CATEGORIES}
        return out

    def purge(self, category):
        """Delete every clip in one category. Refuses (deleting nothing) if the category holds
        anything but regular clips."""
        with _Dirs(self) as d:
            fd = d.cat(category)
            clips, special = self._scan(fd)
            if special:
                raise SpoolError('%s holds non-clip entries %s; nothing deleted' % (category, sorted(special)[:5]))
            for name, _ in clips:
                _regular(name, fd)
                os.unlink(name, dir_fd=fd)
        return len(clips)
