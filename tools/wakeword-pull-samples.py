#!/usr/bin/env python3
"""Copy REVIEWED wake-word clips from a Mirror's spool to the training tree on zeus.

Run by a person on zeus; never automatic. Reads (ssh, read-only unless --purge) the
Mirror's spool categories positive/, background/, false_triggers/ (never unreviewed/),
checks every file is a 16 kHz mono 16-bit WAV of at most 30 s, and copies it into
  /fast-pool/projects/lumenos-wakeword/data/real/{positive,background,false_triggers}/
with a "<mirror-label>-" prefix. Existing files are never overwritten.

  tools/wakeword-pull-samples.py --host root@192.168.1.196 --label mirror1 [--dry-run]
  tools/wakeword-pull-samples.py ... --purge     # then delete the copied categories on the Mirror

Background audio may contain household speech: only pull it with everyone's OK.
"""
import argparse
import io
import re
import subprocess
import sys
import tarfile
import wave
from pathlib import Path

CATEGORIES = ('positive', 'background', 'false_triggers')
DEST = Path('/fast-pool/projects/lumenos-wakeword/data/real')
SPOOL = '/var/lib/lumenos-wakeword/spool'
NAME = re.compile(r'[0-9]{8}T[0-9]{6}Z-[a-z0-9_-]{1,48}\.wav\Z')


def valid_wav(raw):
    try:
        with wave.open(io.BytesIO(raw), 'rb') as w:
            return (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 16000) and w.getnframes() <= 30 * 16000
    except (wave.Error, EOFError):
        return False


def unpack(stream, dest, label, dry_run):
    counts = {c: 0 for c in CATEGORIES}
    rejected = []
    with tarfile.open(fileobj=stream, mode='r|') as tar:
        for member in tar:
            parts = member.name.split('/')
            if not member.isfile():
                continue
            if len(parts) != 2 or parts[0] not in CATEGORIES or not NAME.fullmatch(parts[1]) or member.size > 2 << 20:
                rejected.append(member.name)
                continue
            raw = tar.extractfile(member).read()
            if not valid_wav(raw):
                rejected.append(member.name)
                continue
            target = dest / parts[0] / ('%s-%s' % (label, parts[1]))
            if target.exists():
                continue
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                with open(target, 'xb') as handle:
                    handle.write(raw)
            counts[parts[0]] += 1
    return counts, rejected


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--host', required=True, help='ssh destination, e.g. root@192.168.1.196')
    p.add_argument('--label', required=True, help='prefix for copied files, [a-z0-9-]{1,24}')
    p.add_argument('--dest', type=Path, default=DEST)
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--purge', action='store_true', help='delete the copied categories on the Mirror afterwards')
    args = p.parse_args(argv)
    if not re.fullmatch(r'[a-z0-9-]{1,24}', args.label) or args.host.startswith('-'):
        p.error('bad --label or --host')
    remote = 'cd %s && tar -cf - --ignore-failed-read %s' % (SPOOL, ' '.join(CATEGORIES))
    proc = subprocess.Popen(['ssh', '-o', 'BatchMode=yes', args.host, remote], stdout=subprocess.PIPE)
    counts, rejected = unpack(proc.stdout, args.dest, args.label, args.dry_run)
    if proc.wait() != 0:
        print('ssh/tar failed; nothing purged', file=sys.stderr)
        return 1
    print({'copied' if not args.dry_run else 'would_copy': counts, 'rejected': rejected})
    if args.purge and not args.dry_run and not rejected:
        for cat in CATEGORIES:
            subprocess.run(['ssh', '-o', 'BatchMode=yes', args.host,
                            '/opt/lumenos/wakeword/lumenos-wakeword-data purge ' + cat], check=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
