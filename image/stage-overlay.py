#!/usr/bin/env python3
"""Copy rootfs/overlay into an image root with normalized, reproducible modes.

Replaces `cp -a --no-preserve=ownership rootfs/overlay/. ROOT/`, which carried the
checkout's umask (0775 directories, so prepare-control's ancestor checks refuse them),
copied untracked __pycache__/*.pyc, and shipped the DEBUG-only files in every image.

- Directories the overlay creates or shares get 0755; regular files 0755 if the source
  has any execute bit, else 0644; symlinks are recreated as links (never followed).
- Ownership is the builder's (root in the image build); nothing is preserved.
- __pycache__ directories and *.pyc files are never copied.
- DEBUG_ONLY files are copied only with --flavor debug. A release root must not contain
  them (check-image-profile.py refuses them unless the build says debug).
"""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys

# Remove-for-release files (commits 43881a6, f941549). Keep in sync with
# check-image-profile.py DEBUG_ONLY_FILES (a test asserts they match).
DEBUG_ONLY = (
    "etc/lumenos/debug-screenshots",
    "etc/ssh/sshd_config.d/10-lumenos-debug.conf",
    "etc/systemd/journald.conf.d/50-lumenos-debug.conf",
    "etc/systemd/system/lumenos-debug-status.service",
    "etc/systemd/system/lumenos-debug-status.timer",
    "usr/local/sbin/lumenos-debug-status",
)
FLAVORS = ("release", "debug")


def skipped(rel):
    parts = PurePosixPath(rel).parts
    return "__pycache__" in parts or rel.endswith(".pyc")


def plan(overlay, flavor):
    """Return [(relative path, kind)] in copy order, after exclusions."""
    if flavor not in FLAVORS:
        raise ValueError("flavor must be release or debug")
    overlay = Path(overlay)
    entries = []
    for dirpath, dirnames, filenames in os.walk(overlay):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        base = Path(dirpath)
        for name in sorted(dirnames) + sorted(filenames):
            path = base / name
            rel = path.relative_to(overlay).as_posix()
            if skipped(rel) or (flavor == "release" and rel in DEBUG_ONLY):
                continue
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                kind = "link"
            elif stat.S_ISDIR(info.st_mode):
                kind = "dir"
            elif stat.S_ISREG(info.st_mode):
                kind = "exec" if info.st_mode & 0o111 else "file"
            else:
                raise ValueError("unsupported overlay entry: " + rel)
            entries.append((rel, kind))
    missing = [rel for rel in DEBUG_ONLY if not (overlay / rel).is_file()]
    if missing:
        raise ValueError("DEBUG_ONLY list names files the overlay lacks: %r" % missing)
    return entries


def ensure_dir(root, rel):
    current = root
    for part in PurePosixPath(rel).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("overlay directory crosses a symlink in the image: " + rel)
        if not current.exists():
            current.mkdir()
        elif not current.is_dir():
            raise ValueError("overlay directory collides with a file: " + rel)
        current.chmod(0o755)


def stage(overlay, root, flavor):
    overlay, root = Path(overlay), Path(root)
    copied = {"dirs": 0, "files": 0, "links": 0}
    for rel, kind in plan(overlay, flavor):
        source, target = overlay / rel, root / rel
        if kind == "dir":
            ensure_dir(root, rel)
            copied["dirs"] += 1
            continue
        ensure_dir(root, PurePosixPath(rel).parent.as_posix()) if "/" in rel else None
        if target.is_symlink() or target.exists():
            if target.is_dir() and not target.is_symlink():
                raise ValueError("overlay file collides with a directory: " + rel)
            target.unlink()
        if kind == "link":
            os.symlink(os.readlink(source), target)
            copied["links"] += 1
        else:
            shutil.copyfile(source, target, follow_symlinks=False)
            target.chmod(0o755 if kind == "exec" else 0o644)
            copied["files"] += 1
    return {"flavor": flavor, **copied}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--overlay", required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--flavor", choices=FLAVORS, default="release")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(stage(args.overlay, args.root, args.flavor), sort_keys=True))
    except (OSError, ValueError) as error:
        print("overlay staging FAILED: %s" % error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
