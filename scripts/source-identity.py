#!/usr/bin/env python3
"""Report the exact source commit a build runs from, or refuse before any destructive work.

    source-identity.py --repo DIR [--require-clean] [--expect-commit SHA] [--bind-mount]

Prints one JSON line: {"commit": "<40 hex>", "tree_clean": true|false}.

The image overlay is copied from committed git blobs (image/copy-overlay.py) and the
build receipts record this commit, so git metadata must be readable. There is no
fallback to walking working-tree files: an unreadable gitdir is a hard refusal with
the reason. Typical causes:

- a `git worktree` checkout bind-mounted into a container: its .git file points at
  <main checkout>/.git/worktrees/<name>, which is outside the mount (--bind-mount
  checks for exactly this on the host before docker starts);
- git's safe.directory refusal when the container user differs from the checkout
  owner (scripts/build-in-container.sh sets safe.directory for /workspace).

--require-clean refuses tracked modifications and untracked, non-ignored files (a
release image must be reproducible from the commit alone). --expect-commit refuses if
HEAD moved since the build started.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

HINT = ('build from a full clone (git clone, not git worktree) or make the git directory '
        'available at the same path; nothing was built or deleted')


class SourceError(Exception):
    pass


def git(repo, *args):
    proc = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        raise SourceError('git %s failed in %s: %s; %s' % (
            ' '.join(args), repo, detail[-1] if detail else 'exit %d' % proc.returncode, HINT))
    return proc.stdout


def inside(path, root):
    path, root = Path(path).resolve(), Path(root).resolve()
    return path == root or root in path.parents


def identity(repo, require_clean=False, expect_commit=None, bind_mount=False):
    repo = Path(repo).resolve(strict=True)
    git_dir = git(repo, 'rev-parse', '--absolute-git-dir').strip()
    common = git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').strip()
    if bind_mount:
        for name, path in (('git directory', git_dir), ('git common directory', common)):
            if not inside(path, repo):
                raise SourceError('%s %s is outside %s, so a container that mounts only the '
                                  'checkout cannot read it; %s' % (name, path, repo, HINT))
    commit = git(repo, 'rev-parse', '--verify', 'HEAD^{commit}').strip()
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise SourceError('HEAD is not a full sha1 commit: %r' % commit)
    status = git(repo, 'status', '--porcelain=v1', '-z', '--untracked-files=normal')
    dirty = [entry[3:] for entry in status.split('\0') if entry[:2].strip()]
    if expect_commit is not None and commit != expect_commit:
        raise SourceError('HEAD moved during the build: started at %s, now %s' % (expect_commit, commit))
    if require_clean and dirty:
        raise SourceError('release builds need a clean checkout; changed or untracked: %s%s' % (
            ', '.join(dirty[:8]), ' (+%d more)' % (len(dirty) - 8) if len(dirty) > 8 else ''))
    return {'commit': commit, 'tree_clean': not dirty}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--repo', required=True)
    ap.add_argument('--require-clean', action='store_true')
    ap.add_argument('--expect-commit')
    ap.add_argument('--bind-mount', action='store_true',
                    help='also require the git directories to live inside --repo')
    a = ap.parse_args(argv)
    try:
        result = identity(a.repo, a.require_clean, a.expect_commit, a.bind_mount)
    except (SourceError, OSError) as error:
        print('source identity REFUSED: %s' % error, file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
