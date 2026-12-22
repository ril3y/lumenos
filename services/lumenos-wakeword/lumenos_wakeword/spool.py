"""Data-collection spool (OFF unless collect.enabled is true in the config).

Layout under the spool root (mode 0700, readable only by root and the service user):
  unreviewed/       2 s clips around each trigger, saved by the daemon in collection mode
  positive/         reviewed real "hey lumen" (or recorded with `lumenos-wakeword-data record`)
  false_triggers/   reviewed clips that fired on something else
  background/       room audio recorded with `lumenos-wakeword-data background` (consent required)
Files are 16 kHz mono 16-bit WAV, mode 0600. Nothing here is ever uploaded automatically;
tools/wakeword-pull-samples.sh copies reviewed categories to zeus when a person runs it.
"""
import os
import re
import time
from pathlib import Path

from .audio import wav_bytes

CATEGORIES = ('unreviewed', 'positive', 'false_triggers', 'background')
NAME = re.compile(r'[0-9]{8}T[0-9]{6}Z-[a-z0-9_-]{1,48}\.wav\Z')


class SpoolFull(Exception):
    pass


class Spool:
    def __init__(self, root, max_files, max_bytes):
        self.root = Path(root)
        self.max_files, self.max_bytes = max_files, max_bytes

    def ensure(self):
        old = os.umask(0o077)
        try:
            self.root.mkdir(mode=0o700, parents=False, exist_ok=True)
            for cat in CATEGORIES:
                (self.root / cat).mkdir(mode=0o700, exist_ok=True)
        finally:
            os.umask(old)
        if os.geteuid() == 0:
            # Run by root (lumenos-wakeword-data): keep the directories owned like the
            # service's StateDirectory so the daemon can still save trigger clips.
            parent = self.root.parent.stat()
            for path in [self.root] + [self.root / cat for cat in CATEGORIES]:
                os.chown(path, parent.st_uid, parent.st_gid, follow_symlinks=False)

    def usage(self):
        files = size = 0
        for cat in CATEGORIES:
            d = self.root / cat
            if d.is_dir():
                for entry in os.scandir(d):
                    if entry.is_file(follow_symlinks=False):
                        files += 1
                        size += entry.stat(follow_symlinks=False).st_size
        return files, size

    def save(self, category, samples, tag):
        if category not in CATEGORIES:
            raise ValueError('unknown spool category')
        data = wav_bytes(samples)
        files, size = self.usage()
        if files + 1 > self.max_files or size + len(data) > self.max_bytes:
            raise SpoolFull('spool limit reached (%d files, %d bytes)' % (files, size))
        stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
        tag = re.sub(r'[^a-z0-9_-]', '-', tag.lower())[:40] or 'clip'
        directory = self.root / category
        for n in range(1000):
            name = '%s-%s%s.wav' % (stamp, tag, '' if n == 0 else '-%d' % n)
            target = directory / name
            if not target.exists():
                break
        tmp = directory / ('.' + name + '.tmp')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.rename(tmp, target)
        return target

    def label(self, name, category):
        """Move one unreviewed clip into a reviewed category ('delete' removes it)."""
        if not NAME.fullmatch(name):
            raise ValueError('not a spool clip name')
        if category not in ('positive', 'false_triggers', 'delete'):
            raise ValueError('label must be positive, false_triggers or delete')
        source = self.root / 'unreviewed' / name
        if not source.is_file() or source.is_symlink():
            raise FileNotFoundError(name)
        if category == 'delete':
            source.unlink()
            return None
        target = self.root / category / name
        os.rename(source, target)
        return target

    def listing(self):
        out = {}
        for cat in CATEGORIES:
            d = self.root / cat
            out[cat] = sorted(p.name for p in d.glob('*.wav')) if d.is_dir() else []
        return out

    def purge(self, category):
        if category not in CATEGORIES:
            raise ValueError('unknown spool category')
        count = 0
        for path in (self.root / category).glob('*.wav'):
            path.unlink()
            count += 1
        return count
