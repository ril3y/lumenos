#!/usr/bin/env python3
"""Derive a new generic image from a verified parent image: runtime layer only.

Use this when a change touches only files the image build copies or packages
offline (rootfs/overlay, the web kiosk + updater, the pinned UI release). It
does NOT rebuild Debian packages, the kernel, Mesa or GC520: those come from the
parent unchanged. For anything else, run the full `make image`.

What it does, with no mounts, no root and no target code run:
 1. Verify the parent rootfs bytes and boot image against given sha256s.
 2. Extract the parent (debugfs rdump under fakeroot, so owners are kept), then put back the
    setuid, setgid and sticky bits rdump drops, from the parent's own inode modes.
 3. Re-apply this repo's runtime layer onto the extraction: the whole overlay,
    image/prepare-web-kiosk.py, image/prepare-ui-release.py, the update timer.
 4. Diff the trees; refuse changes outside the runtime layer.
 5. Apply only the diff to a copy of the parent ext4 with debugfs (unchanged
    inodes and xattrs are kept), e2fsck, then extract the result again and
    require it to equal the staged tree exactly (bytes, modes, owners, links).
 6. Re-run the static Mesa/GC520 dependency audits and the image profile on
    that read-back, then write the artifacts, bundle and release archive.

    image/derive-from-parent.py --parent-rootfs P --parent-rootfs-sha256 H \\
        --parent-dist DIR --kernel-dist DIR --work NEW_EMPTY_DIR --tag TAG \\
        [--ui-cache DIR]
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
EPOCH = 1793365601
DEBUGFS = '/usr/sbin/debugfs'
# The runtime layer: paths this derivation may add, change or remove.
ALLOWED = ('etc/', 'usr/local/', 'usr/share/lumenos/', 'opt/lumenos/ui', 'opt/lumenos/dim/', 'home/mirror/lumenos',
           'var/lib/lumenos-update', 'usr/lib/sysusers.d/lumenos-web.conf')
# With --gc520-dist only the component receipt may change: a reproducible rebuild
# must give byte-identical binaries (anything else under the prefix is refused).
GC520_RECEIPT = 'opt/lumenos/gc520/0.1.0/component.json'
# Parent receipts reused unchanged (they describe layers this derivation does not touch).
REUSED = ('image-gpu-packages.json', 'image-hardware-acceptance-packages.json', 'gc520-component.json',
          'image-gc520-packages.json', 'gc520-tests-0.1.0.tar.xz', 'mesa-component.json',
          'image-web-packages.json', 'image-ui-packages.json',
          'installed-packages.tsv', 'userspace-inputs.json', 'kernel-build.json', 'kernel-checks.json',
          'mirror-boot.img')


def sha(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def run(*args, log=None, **kw):
    if log is None:
        return subprocess.run(list(map(str, args)), check=True, **kw)
    with open(log, 'w') as out:
        return subprocess.run(list(map(str, args)), check=True, stdout=out, stderr=subprocess.STDOUT, **kw)


def debugfs_script(image, commands):
    """stdout of `debugfs -f` running commands on image. The command file lives in a private
    temporary directory: the image's own directory is never written (it may be read-only, shared
    or hold other files)."""
    with tempfile.TemporaryDirectory(prefix='lumenos-debugfs-') as tmp:
        script = Path(tmp) / 'commands'
        with open(script, 'x') as stream:
            stream.write(commands)
        return run(DEBUGFS, '-f', script, image, capture_output=True, text=True).stdout


LS_ROW = re.compile(r'/(\d+)/([0-7]+)/(\d+)/(\d+)/([^/]*)/(\d*)/')


def ext4_modes(image):
    """{path: st_mode} for every entry under / of an ext4 image, read with debugfs ls -p."""
    modes, level = {}, ['']
    while level:
        bad = [d for d in level if '"' in d or '\n' in d]
        if bad:
            raise ValueError('path debugfs cannot quote: %r' % bad[:3])
        out = debugfs_script(image, ''.join('ls -p "/%s"\n' % d for d in level))
        below, current, seen = [], None, 0
        for line in out.splitlines():
            if line.startswith('debugfs: ls -p "/'):
                current, seen = line[len('debugfs: ls -p "/'):-1], seen + 1
                continue
            row = LS_ROW.fullmatch(line)
            if row is None:
                if line.strip():
                    raise ValueError('unparsed debugfs ls line under /%s: %r' % (current, line))
                continue
            name = row.group(5)
            if current is None or name in ('.', '..') or (name == '' and row.group(1) == '0'):
                continue   # unused directory slots (lost+found keeps empty ones)
            if name == '':
                raise ValueError('unnamed live entry under /%s: %r' % (current, line))
            path = name if not current else current + '/' + name
            modes[path] = int(row.group(2), 8)
            if stat.S_ISDIR(modes[path]):
                below.append(path)
        if seen != len(level):
            raise ValueError('debugfs answered %d of %d directory listings' % (seen, len(level)))
        level = below
    return modes


def restore_special_modes(root, image):
    """Runs under fakeroot right after `debugfs rdump`: rdump writes only the rwx bits, so
    setuid, setgid and sticky (sudo, su, passwd, /var/tmp) come back here from the image's own
    inodes. Any other difference from the image is refused. Returns the paths restored."""
    root, want = Path(root), ext4_modes(image)
    have = {}
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(directory) / name
            have[path.relative_to(root).as_posix()] = path.lstat().st_mode
    if have.keys() != want.keys():
        diff = sorted(have.keys() ^ want.keys())
        raise ValueError('extracted tree and image listing differ at %d paths, e.g. %s' % (len(diff), diff[:5]))
    restored = []
    for path in sorted(have):   # check everything first: a refusal changes nothing
        got, mode = have[path], want[path]
        if stat.S_IFMT(got) != stat.S_IFMT(mode):
            raise ValueError('file type differs from the image at ' + path)
        if stat.S_ISLNK(got) or stat.S_IMODE(got) == stat.S_IMODE(mode):
            continue
        if stat.S_IMODE(got) != stat.S_IMODE(mode) & 0o777:
            raise ValueError('mode %o differs from the image (%o) at %s' % (got, mode, path))
        restored.append(path)
    for path in restored:
        mode = want[path]
        os.chmod(root / path, stat.S_IMODE(mode))
        if stat.S_IMODE((root / path).lstat().st_mode) != stat.S_IMODE(mode):
            raise ValueError('could not restore mode %o at %s' % (stat.S_IMODE(mode), path))
    return restored


def capture(root):
    rows = {}
    root = Path(root)
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(directory) / name
            info = path.lstat()
            row = {'mode': info.st_mode, 'uid': info.st_uid, 'gid': info.st_gid}
            if stat.S_ISLNK(info.st_mode):
                row['link'] = os.readlink(path)
            elif stat.S_ISREG(info.st_mode):
                row['sha256'] = sha(path)
                row['bytes'] = info.st_size
            elif not stat.S_ISDIR(info.st_mode):
                raise ValueError('unexpected special file ' + str(path.relative_to(root)))
            rows[path.relative_to(root).as_posix()] = row
    return rows


# This runtime-only tool does not replace the owner-control component. A1 moves
# both sides of a private socket together, so retaining an old control source is
# never a compatible web-only derivation. Use a full image build for that move.
CONTROL_COUPLED_SOURCES = {
    'usr/local/lib/lumenos-control/' + name: 'services/lumenos-control/server/' + name
    for name in ('runtime.py', 'config_policy.py', 'bootstrap.py')}
CONTROL_COUPLED_SOURCES.update({
    'etc/systemd/system/' + name: 'services/lumenos-control/server/' + name
    for name in ('lumenos-control.service', 'lumenos-control-apps@.service')})

def require_control_compatible(root):
    root = Path(root)
    for name, source in CONTROL_COUPLED_SOURCES.items():
        path = root / name
        for part in (path, *path.parents):
            if part == root:
                break
            if part.is_symlink():
                raise ValueError('A1 requires a full image build: linked parent control ' + name)
        if not path.is_file() or path.read_bytes() != (REPO / source).read_bytes():
            raise ValueError('A1 requires a full image build: parent control differs: ' + name)
    tmpfiles = root / 'usr/lib/tmpfiles.d/lumenos-indicator.conf'
    if (not tmpfiles.is_file() or tmpfiles.is_symlink()
            or 'd /run/lumenos-kiosk-proxy 2750 lumenos-control lumenos-web -' not in tmpfiles.read_text().splitlines()):
        raise ValueError('A1 requires a full image build: parent control proxy directory is absent')


def validate_parent_control(root):
    spec = importlib.util.spec_from_file_location('derive_parent_control', REPO / 'image/prepare-control.py')
    policy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(policy)
    try:
        policy.validate(root, owner=os.getuid())
    except (OSError, ValueError, KeyError) as error:
        raise ValueError('A1 requires a full image build: parent control receipt: ' + str(error)) from error


def stage(root, out, ui_cache, kdist, kver, gc520_dist=None):
    """Runs under fakeroot: re-apply the runtime layer onto the parent extraction."""
    root = Path(root)
    require_control_compatible(root)
    validate_parent_control(root)
    # Old in-tree UI copies are replaced by the release under /opt/lumenos/ui.
    for name in ('usr/share/lumenos/www', 'usr/local/lib/lumenos-ui'):
        if (root / name).is_dir() and not (root / name).is_symlink():
            shutil.rmtree(root / name)
    for name in ('usr/share/lumenos/web-component.json', 'home/mirror/lumenos'):
        if os.path.lexists(root / name):
            (root / name).unlink()
    # Only git-tracked overlay files: a checkout also holds untracked build/test
    # leftovers (e.g. __pycache__ from tests that load the sbin scripts).
    overlay = REPO / 'rootfs/overlay'
    tracked = run('git', '-C', REPO, 'ls-files', '-z', '--', 'rootfs/overlay',
                  capture_output=True).stdout.decode().split('\0')
    for name in sorted(filter(None, tracked)):
        source = REPO / name
        rel = source.relative_to(overlay)
        target = root / rel
        if source.is_symlink() or not source.is_file():
            raise ValueError('overlay entries must be ordinary files: ' + str(rel))
        if target.is_symlink() and os.readlink(target) == '/dev/null':
            continue   # masked by the build (systemctl mask) after the overlay copy: keep it masked
        if os.path.lexists(target) and (target.is_symlink() or not target.is_file()):
            raise ValueError('overlay would replace a non-file: ' + str(rel))
        for parent in reversed(rel.parents[:-1]):
            if not (root / parent).is_dir():
                (root / parent).mkdir(mode=0o755)
        data = source.read_bytes()
        if target.is_file() and target.read_bytes() == data:
            continue   # unchanged: keep the parent's inode, mode and owner as they are
        target.write_bytes(data)
        executable = source.stat().st_mode & 0o111 or rel.parts[:3] in (('usr', 'local', 'sbin'), ('usr', 'local', 'bin'))
        os.chown(target, 0, 0)
        target.chmod(0o755 if executable else 0o644)
    # Stale bytecode of the sbin scripts, copied into earlier images from a
    # build checkout; python never uses it for scripts run directly.
    cache = root / 'usr/local/sbin/__pycache__'
    if cache.is_dir() and not cache.is_symlink():
        shutil.rmtree(cache)
    if gc520_dist:
        # Re-install the component so its receipt binds the current packaging source.
        shutil.rmtree(root / 'opt/lumenos/gc520/0.1.0')
        run(sys.executable, '-I', REPO / 'image/prepare-gc520.py', '--root', root, '--dist', gc520_dist,
            '--receipt', out / 'gc520-component.json')
        shutil.copyfile(Path(gc520_dist) / 'gc520-tests-0.1.0.tar.xz', out / 'gc520-tests-0.1.0.tar.xz')
    # Userland follows current source even when the kernel dist is reused.
    run(sys.executable, '-I', REPO / 'image/prepare-button.py', '--root', root,
        '--receipt', out / 'button-component.json')
    for source, rel, mode in ((Path(kdist) / f'modules/lib/modules/{kver}/extra/mirror_reset_now.ko',
                               'usr/local/lib/mirror-reboot/mirror_reset_now.ko', 0o644),):
        shutil.copyfile(source, root / rel)
        os.chown(root / rel, 0, 0)
        (root / rel).chmod(mode)
    # A parent that already carries the pinned UI release (any image derived
    # since 8a36227) is re-installed from the lock, like gc520 above.
    if (root / 'opt/lumenos/ui').is_dir() and not (root / 'opt/lumenos/ui').is_symlink():
        shutil.rmtree(root / 'opt/lumenos/ui')
    for script, extra in (('image/prepare-web-kiosk.py', ['--receipt', out / 'web-component.json']),
                          ('image/prepare-indicator-atlas.py', []),
                          ('image/prepare-ui-release.py', ['--lock', REPO / 'build/locks/lumenos-ui.json',
                                                           '--receipt', out / 'ui-component.json']
                           + (['--cache', ui_cache] if ui_cache else []))):
        run(sys.executable, '-I', REPO / script, '--root', root, *extra)
    # Host sysusers edits only this extracted root's account databases, never the
    # host's /etc and never target executables. Boot sysusers repeats on shared /etc.
    run('systemd-sysusers', '--root=' + str(Path(root).resolve()),
        'lumenos-control.conf', 'lumenos-web.conf')
    # As build-image.sh: owner-controlled services start disabled, so a parent's stale
    # boot links (older images enabled them) are removed from the generic staged image.
    prune_default_off_links(root)
    remove_retired(root)
    restage_dim(root, out)
    # As `systemctl enable` in build-image.sh: [Install] WantedBy= links.
    for target, unit in (('sysinit.target', 'lumenos-page-accounts.service'),
                         ('sockets.target', 'lumenos-web.socket'),
                         ('timers.target', 'lumenos-update.timer'),
                         ('multi-user.target', 'lumenos-update-recover.service'),
                         ('timers.target', 'lumenos-debug-status.timer'),  # DEBUG build only
                         ('lumenos-compositor.service', 'lumenos-gc520-session.service'),
                         ('lumenos-compositor.service', 'lumenos-media.service')):
        wants = root / 'etc/systemd/system' / (target + '.wants')
        if not wants.is_dir():
            wants.mkdir(mode=0o755)
        link = wants / unit
        if not os.path.lexists(link):
            link.symlink_to('/etc/systemd/system/' + unit)


# Owner-controlled in Services (registry default off); never boot-enabled in a generic image.
DEFAULT_OFF_UNITS = ('camhub.service', 'lumenos-lightsensor.service', 'lumenos-motion.service',
                     'lumenos-dim.service', 'lumenos-presence-cam.service', 'lumenos-wakeword.service')


def prune_default_off_links(root):
    """Remove multi-user.target.wants links for DEFAULT_OFF_UNITS in a staged image root.
    Only a symlink or regular file directly inside a real (non-symlink) wants directory is
    removed; nothing is followed and nothing outside that directory is touched."""
    wants = Path(root) / 'etc/systemd/system/multi-user.target.wants'
    for part in (Path(root) / 'etc', Path(root) / 'etc/systemd', Path(root) / 'etc/systemd/system', wants):
        if part.is_symlink():
            raise ValueError('refusing symlinked systemd path in staged image: ' + str(part.relative_to(root)))
    if not wants.is_dir():
        return []
    removed = []
    for unit in DEFAULT_OFF_UNITS:
        link = wants / unit
        if not os.path.lexists(link):
            continue
        if not (link.is_symlink() or stat.S_ISREG(link.lstat().st_mode)):
            raise ValueError('unexpected non-link boot entry: ' + unit)
        link.unlink()
        removed.append(unit)
    return removed


# Retired components a parent image may still carry (lumenos-motion -> lumenos-presence-cam).
# The registry entry matters most: the current service policy rejects it, so a stale copy breaks Services.
RETIRED_FILES = ('etc/systemd/system/lumenos-motion.service', 'usr/local/sbin/lumenos-motion',
                 'usr/share/lumenos/services/motion.json')


def remove_retired(root):
    """Delete RETIRED_FILES from a staged image root: only regular files or symlinks, never followed."""
    removed = []
    for name in RETIRED_FILES:
        path = Path(root) / name
        for parent in reversed(Path(name).parents[:-1]):
            if (Path(root) / parent).is_symlink():
                raise ValueError('refusing symlinked parent for retired file: ' + str(parent))
        if not os.path.lexists(path):
            continue
        if not (path.is_symlink() or stat.S_ISREG(path.lstat().st_mode)):
            raise ValueError('retired path is not a file: ' + name)
        path.unlink()
        removed.append(name)
    return removed


def restage_dim(root, out):
    """As build-image.sh: re-package the dim component from this commit (never reuse the
    parent's units or receipt) and write a fresh dim-component.json."""
    run(sys.executable, '-I', REPO / 'image/prepare-dim.py', '--root', root, '--receipt', Path(out) / 'dim-component.json')


def debugfs_plan(old, new, stage_root, allowed=ALLOWED):
    def quote(value):
        if any(c in value for c in '\n\r\x00"\\'):
            raise ValueError('unsupported debugfs path ' + repr(value))
        return '"' + value + '"'
    kind = lambda row: stat.S_IFMT(row['mode'])
    removed = sorted((old.keys() - new.keys()) | {p for p in old.keys() & new.keys() if kind(old[p]) != kind(new[p])},
                     key=lambda p: (-p.count('/'), p))
    changed = sorted(p for p in new if p not in old or old[p] != new[p])
    for path in removed + changed:
        if not path.startswith(allowed):
            raise ValueError('change outside the runtime layer: ' + path)
    commands = [('rmdir ' if stat.S_ISDIR(old[p]['mode']) else 'rm ') + quote('/' + p) for p in removed]
    for p in sorted(changed, key=lambda p: (p.count('/'), p)):
        before = None if p in removed else old.get(p)
        row = new[p]
        content = before is None or any(before.get(k) != row.get(k) for k in ('sha256', 'link', 'bytes'))
        if stat.S_ISDIR(row['mode']):
            if before is None:
                commands.append('mkdir ' + quote('/' + p))
        elif content:
            if before is not None:
                commands.append('rm ' + quote('/' + p))
            if stat.S_ISLNK(row['mode']):
                commands.append('symlink ' + quote('/' + p) + ' ' + quote(row['link']))
            else:
                commands.append('write ' + quote(str(Path(stage_root) / p)) + ' ' + quote('/' + p))
        for field, value in (('mode', '0' + format(row['mode'], 'o')), ('uid', str(row['uid'])), ('gid', str(row['gid']))):
            commands.append('set_inode_field ' + quote('/' + p) + ' ' + field + ' ' + value)
    for p in [''] + sorted(new):
        for field in ('atime', 'ctime', 'mtime', 'crtime'):
            commands.append('set_inode_field ' + quote('/' + p) + ' ' + field + ' @' + str(EPOCH))
    return removed, changed, commands


def derive(args):
    work = Path(args.work)
    work.mkdir()
    out = work / 'image-dist'
    out.mkdir()
    dirty = run('git', '-C', REPO, 'status', '--porcelain', capture_output=True, text=True).stdout
    if dirty.strip():
        raise ValueError('repository has uncommitted changes; derive from a commit')
    commit = run('git', '-C', REPO, 'rev-parse', 'HEAD', capture_output=True, text=True).stdout.strip()
    parent = Path(args.parent_rootfs)
    if parent.is_symlink() or sha(parent) != args.parent_rootfs_sha256:
        raise ValueError('parent rootfs bytes differ from the given sha256')
    pdist = Path(args.parent_dist)
    parent_components = json.loads((pdist / 'build-components.json').read_text())
    for name in REUSED:
        if args.gc520_dist and name in ('gc520-component.json', 'gc520-tests-0.1.0.tar.xz'):
            continue   # regenerated from --gc520-dist
        shutil.copy2(pdist / name, out / name)
    if args.parent_boot_sha256 and sha(out / 'mirror-boot.img') != args.parent_boot_sha256:
        raise ValueError('parent boot image differs from the given sha256')
    print('1/6 extract parent', flush=True)
    state = work / 'fakeroot.state'
    stage_root = work / 'stage'
    stage_root.mkdir()
    run('fakeroot', '-s', state, '--', DEBUGFS, '-R', f'rdump / {stage_root}', parent, log=work / 'extract.log')
    run('fakeroot', '-i', state, '-s', state, '--', sys.executable, '-I', __file__, '_restore_modes', stage_root,
        parent, log=work / 'restore-modes.log')
    old = json.loads(run('fakeroot', '-i', state, '--', sys.executable, '-I', __file__, '_capture', stage_root,
                         capture_output=True, text=True).stdout)
    (work / 'parent-tree.json').write_text(json.dumps(old, sort_keys=True) + '\n')
    print('2/6 re-apply runtime layer', flush=True)
    run('fakeroot', '-i', state, '-s', state, '--', sys.executable, '-I', __file__, '_stage', stage_root, out,
        args.ui_cache or '', args.kernel_dist, parent_components['kernel_release'], args.gc520_dist or '',
        log=work / 'stage.log')
    new = json.loads(run('fakeroot', '-i', state, '--', sys.executable, '-I', __file__, '_capture', stage_root,
                         capture_output=True, text=True).stdout)
    (work / 'stage-tree.json').write_text(json.dumps(new, sort_keys=True) + '\n')
    allowed = ALLOWED + ((GC520_RECEIPT,) if args.gc520_dist else ())
    removed, changed, commands = debugfs_plan(old, new, stage_root, allowed)
    (work / 'merge.commands').write_text('\n'.join(commands) + '\n')
    (work / 'merge-plan.json').write_text(json.dumps({'removed': removed, 'changed': changed}, indent=2) + '\n')
    print(f'3/6 merge {len(changed)} changed, {len(removed)} removed', flush=True)
    image = out / 'mirror-rootfs.img'
    shutil.copyfile(parent, image)
    run(DEBUGFS, '-w', '-f', work / 'merge.commands', image, log=work / 'merge.log',
        env={**os.environ, 'E2FSPROGS_FAKE_TIME': str(EPOCH)})
    run('/usr/sbin/e2fsck', '-f', '-n', image, log=work / 'fsck.log')
    print('4/6 independent read-back', flush=True)
    rstate = work / 'readback.state'
    readback = work / 'readback'
    readback.mkdir()
    run('fakeroot', '-s', rstate, '--', DEBUGFS, '-R', f'rdump / {readback}', image, log=work / 'readback.log')
    run('fakeroot', '-i', rstate, '-s', rstate, '--', sys.executable, '-I', __file__, '_restore_modes', readback,
        image, log=work / 'readback-modes.log')
    got = json.loads(run('fakeroot', '-i', rstate, '--', sys.executable, '-I', __file__, '_capture', readback,
                         capture_output=True, text=True).stdout)
    if got != new:
        bad = sorted(k for k in got.keys() | new.keys() if got.get(k) != new.get(k))
        raise ValueError(f'read-back differs from staged tree at {len(bad)} paths, e.g. {bad[:5]}')
    print('5/6 audits and image profile on the read-back', flush=True)
    kdist = Path(args.kernel_dist)
    in_root = ['fakeroot', '-i', rstate, '--', sys.executable, '-I']
    run(*in_root, REPO / 'image/audit-mesa-dependencies.py', '--root', readback,
        '--report', out / 'mesa-static-dependencies.json', log=work / 'audit-mesa.log')
    run(*in_root, REPO / 'image/audit-gc520-dependencies.py', '--root', readback, '--receipt',
        out / 'gc520-component.json', '--report', out / 'gc520-static-dependencies.json', log=work / 'audit-gc520.log')
    run(*in_root, REPO / 'image/check-image-profile.py', 'root', '--root', readback,
        '--kernel-release', parent_components['kernel_release'], '--packages', out / 'image-gpu-packages.json',
        '--hardware-packages', out / 'image-hardware-acceptance-packages.json',
        '--image', kdist / 'Image', '--dtb', kdist / 'imx8mm-mirror.dtb',
        '--ui-component', out / 'ui-component.json', '--ui-packages', out / 'image-ui-packages.json',
        '--gc520-component', out / 'gc520-component.json', '--gc520-dependencies', out / 'gc520-static-dependencies.json',
        '--gc520-packages', out / 'image-gc520-packages.json', '--mesa-component', out / 'mesa-component.json',
        '--mesa-dependencies', out / 'mesa-static-dependencies.json', '--dim-component', out / 'dim-component.json',
        '--web-component', out / 'web-component.json', '--web-packages', out / 'image-web-packages.json',
        '--manifest', out / 'build-components.json', log=work / 'profile.log')
    print('6/6 artifacts, bundle and archive', flush=True)
    run(sys.executable, '-I', REPO / 'image/rootfs-receipt.py', '--image', image, '--output', out / 'rootfs-layout.json')
    layout = json.loads((out / 'rootfs-layout.json').read_text())
    (out / 'SHA256SUMS.raw').write_text(f"{layout['sha256']}  mirror-rootfs.img\n{sha(out / 'mirror-boot.img')}  mirror-boot.img\n")
    (out / 'offline-rootfs-derivation.json').write_text(json.dumps({
        'schema': 1, 'method': 'image/derive-from-parent.py (runtime layer only)', 'source_commit': commit,
        'parent': {'rootfs_sha256': args.parent_rootfs_sha256, 'rootfs_bytes': parent.stat().st_size,
                   'dist': str(pdist), 'ancestry': json.loads((pdist / 'offline-rootfs-derivation.json').read_text())
                   if (pdist / 'offline-rootfs-derivation.json').is_file() else None},
        'changed': len(changed), 'removed': len(removed), 'readback_equals_stage': True,
        'rootfs_sha256': layout['sha256'], 'target_code_executed': False, 'hardware_qualified': False},
        indent=2, sort_keys=True) + '\n')
    run('xz', '-T1', '-6', image)
    expanded = subprocess.Popen(['xz', '-dc', str(image) + '.xz'], stdout=subprocess.PIPE)
    digest = hashlib.sha256()
    while chunk := expanded.stdout.read(1 << 20):
        digest.update(chunk)
    if expanded.wait() != 0 or digest.hexdigest() != layout['sha256']:
        raise ValueError('compressed rootfs does not expand to the verified image')
    run(sys.executable, '-I', REPO / 'image/check-image-profile.py', 'artifacts', '--directory', out)
    (out / 'SHA256SUMS.files').write_text(''.join(
        f'{sha(f)}  {f.name}\n' for f in sorted(out.iterdir())
        if f.is_file() and f.name not in ('SHA256SUMS.files', 'SHA256SUMS.raw')))
    run(sys.executable, '-I', REPO / 'scripts/package-system.py', '--kernel', kdist, '--image', out,
        '--output', work / 'bundle', log=work / 'package-system.log')
    archive = work / f'lumenos-mirror-{args.tag}.tar'
    run(sys.executable, '-I', REPO / 'scripts/package-download.py', '--bundle', work / 'bundle', '--archive', archive,
        '--repository', args.repository, '--tag', args.tag, log=work / 'package-download.log')
    shutil.rmtree(stage_root)
    # One checked descriptor for lemonshatter: where to fetch, and what every layer must hash to.
    release = json.loads((work / f'lumenos-mirror-{args.tag}.release.json').read_text())
    receipts = {name: {'bytes': (out / name).stat().st_size, 'sha256': sha(out / name)}
                for name in ('build-components.json', 'artifact-manifest.json', 'rootfs-layout.json',
                             'offline-rootfs-derivation.json', 'ui-component.json', 'web-component.json')}
    descriptor = {
        'schema': 1, 'kind': 'lumenos-generic-image-candidate',
        'github': {'repository': release['repository'], 'tag': release['tag'], 'asset': release['asset'],
                   'published': False},
        'archive': {'bytes': release['bytes'], 'sha256': release['sha256']},
        'release_manifest_sha256': release['release_manifest_sha256'],
        'rootfs': {'bytes': layout['bytes'], 'sha256': layout['sha256'],
                   'xz_bytes': (out / 'mirror-rootfs.img.xz').stat().st_size,
                   'xz_sha256': sha(out / 'mirror-rootfs.img.xz')},
        'boot': {'bytes': (out / 'mirror-boot.img').stat().st_size, 'sha256': sha(out / 'mirror-boot.img')},
        'kernel_release': parent_components['kernel_release'],
        'source_commit': commit, 'parent_rootfs_sha256': args.parent_rootfs_sha256,
        'receipts': receipts, 'hardware_qualified': False,
        'scope': 'generic image; no per-unit firmware, settings or keys; not hardware qualified'}
    (work / 'candidate-descriptor.json').write_text(json.dumps(descriptor, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'archive': str(archive), 'bytes': archive.stat().st_size, 'sha256': sha(archive),
                      'rootfs_sha256': layout['sha256'], 'source_commit': commit,
                      'changed': len(changed), 'removed': len(removed)}, indent=2))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '_capture':
        print(json.dumps(capture(sys.argv[2]), sort_keys=True))
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == '_restore_modes':
        print(json.dumps(restore_special_modes(sys.argv[2], sys.argv[3])))
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == '_stage':
        stage(sys.argv[2], Path(sys.argv[3]), sys.argv[4] or None, sys.argv[5], sys.argv[6], sys.argv[7] or None)
        return 0
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('parent-rootfs', 'parent-rootfs-sha256', 'parent-dist', 'kernel-dist', 'work', 'tag'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--parent-boot-sha256')
    parser.add_argument('--ui-cache')
    parser.add_argument('--repository', default='ril3y/lumenos', help='GitHub repository of the release')
    parser.add_argument('--gc520-dist', help='reproducible GC520 rebuild (gc520-runtime/build.py output); '
                        'binaries must equal the parent, only the receipt may change')
    try:
        derive(parser.parse_args())
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print('derive FAILED: ' + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
