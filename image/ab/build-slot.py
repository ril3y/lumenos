#!/usr/bin/env python3
"""Build one A/B slot (layout ab-1) from a verified generic LumenOS root image.

    image/ab/build-slot.py --rootfs mirror-rootfs.img[.xz] --rootfs-sha256 H \\
        --kernel-dist DIR --tag TAG --out NEW_DIR

Output, exactly what goes into /slots/<x>/ on the unit's userdata:
    Image  imx8mm-mirror.dtb  initrd  root.img  slot.json

No mounts, no root, no target code run:
 1. Verify the root image bytes (sha256 of the uncompressed ext4).
 2. Extract it with debugfs rdump under fakeroot (owners kept) and read every
    extended attribute with debugfs ea_list (rdump drops them). rdump also keeps only the
    permission bits (mode & 0777): every entry's mode is read with debugfs ls -p, the
    setuid, setgid and sticky bits are put back (sudo, su, passwd, /tmp), and the extracted
    tree must then carry exactly the image's modes.
 3. Adapt the tree for a read-only slot root:
    - the A/B runtime: lumenos-abctl, lumenos-os-update with its timer, lumenos-boot-ok
      and the systemd watchdog setting (services/lumenos-ab);
    - kernel modules, mirror-buttond and the reboot module come from --kernel-dist
      (an ab1-profile kernel: everything the initramfs needs is built in);
    - /etc/fstab no longer mounts / (the initramfs did; a remount would fail);
    - /lumenos/userdata exists (the initramfs moves userdata there).
 4. mksquashfs (zstd) under fakeroot, re-attaching each xattr by pseudo definition.
 5. Extract root.img again and require the tree (bytes, modes, owners, links) and
    every xattr to equal the adapted tree exactly.
 6. Add the kernel, DTB and initramfs, and write slot.json with every file's sha256.
"""
import argparse
import hashlib
import importlib.util
import json
import lzma
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEBUGFS = '/usr/sbin/debugfs'
LAYOUT = 'ab-1'
# lumenos-update's VERSION_RE: the OS release version a slot records.
VERSION = re.compile(r'^([0-9]+)\.([0-9]+)\.([0-9]+)(?:-([0-9A-Za-z.]+))?$')
AB = 'services/lumenos-ab/'
# The A/B runtime: control-block tool, system updater, its units and the watchdog setting.
AB_FILES = ((AB + 'lumenos-abctl', 'usr/local/sbin/lumenos-abctl', 0o755),
            (AB + 'lumenos-os-update', 'usr/local/sbin/lumenos-os-update', 0o755),
            (AB + 'lumenos-os-update.service', 'etc/systemd/system/lumenos-os-update.service', 0o644),
            (AB + 'lumenos-os-update.timer', 'etc/systemd/system/lumenos-os-update.timer', 0o644),
            (AB + 'lumenos-boot-ok.service', 'etc/systemd/system/lumenos-boot-ok.service', 0o644),
            (AB + 'lumenos-watchdog.conf', 'etc/systemd/system.conf.d/lumenos-watchdog.conf', 0o644),
            (AB + 'os-update.conf', 'usr/share/lumenos/update/os-update.conf', 0o644))
FSTAB = 'tmpfs  /tmp  tmpfs  defaults,nosuid,nodev,mode=1777  0 0\n'
_spec = importlib.util.spec_from_file_location('derive', REPO / 'image/derive-from-parent.py')
D = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(D)
_spec = importlib.util.spec_from_file_location('initramfs', REPO / 'image/ab/build-initramfs.py')
I = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(I)
sha, run, capture = D.sha, D.run, D.capture


def in_fakeroot(state, *args, save=False, **kw):
    flags = ['-i', state] if Path(state).exists() else []
    if save or not flags:
        flags += ['-s', state]
    return run('fakeroot', *flags, '--', *args, **kw)


def read_xattrs(image, paths):
    """{path: {name: hex}} for every path with extended attributes, via debugfs ea_list."""
    commands = Path(str(image) + '.ea-commands')
    bad = [p for p in paths if '"' in p or '\n' in p]
    if bad:
        raise ValueError('path debugfs cannot quote: %r' % bad[:3])
    commands.write_text(''.join('ea_list "/%s"\n' % p for p in paths))
    out = run(DEBUGFS, '-f', commands, image, capture_output=True, text=True).stdout
    commands.unlink()
    found, current, seen = {}, None, 0
    for line in out.splitlines():
        if line.startswith('debugfs: ea_list "'):
            current = line[len('debugfs: ea_list "/'):-1]
            seen += 1
            continue
        m = re.match(r'\s+(\S+) \((\d+)\) = ((?:[0-9a-f]{2} )*)$', line)
        if m:
            value = bytes.fromhex(m.group(3))
            if len(value) != int(m.group(2)):
                raise ValueError('xattr %s on %s: length mismatch' % (m.group(1), current))
            found.setdefault(current, {})[m.group(1)] = value.hex()
        elif line.strip().startswith(('security.', 'user.', 'trusted.', 'system.')):
            raise ValueError('unparsed xattr line for %s: %r' % (current, line))
    if seen != len(paths):
        raise ValueError('debugfs answered %d of %d xattr queries' % (seen, len(paths)))
    return found



def read_modes(image, dirs):
    """{path: st_mode} for every entry of the given directories, as the ext4 image stores it."""
    commands = Path(str(image) + '.ls-commands')
    bad = [p for p in dirs if '"' in p or '\n' in p]
    if bad:
        raise ValueError('path debugfs cannot quote: %r' % bad[:3])
    commands.write_text(''.join('ls -p "/%s"\n' % p for p in dirs))
    out = run(DEBUGFS, '-f', commands, image, capture_output=True, text=True).stdout
    commands.unlink()
    modes, current, seen = {}, None, 0
    for line in out.splitlines():
        if line.startswith('debugfs: ls -p "'):
            current = line[len('debugfs: ls -p "/'):-1]
            seen += 1
            continue
        if not line.startswith('/'):
            continue
        fields = line.split('/')   # /inode/mode/uid/gid/name/size/ ; a name has no '/'
        if len(fields) != 8 or current is None:
            raise ValueError('unparsed debugfs ls line under %r: %r' % (current, line))
        name = fields[5]
        if name in ('.', '..') or (fields[1] == '0' and not name):
            continue   # lost+found holds empty (inode 0) slots
        modes[(current + '/' + name) if current else name] = int(fields[2], 8)
    if seen != len(dirs):
        raise ValueError('debugfs answered %d of %d directory listings' % (seen, len(dirs)))
    return modes


def restore_special_modes(root, modes):
    """Runs under fakeroot: put back the setuid, setgid and sticky bits rdump drops."""
    root = Path(root)
    for rel, mode in sorted(json.loads(Path(modes).read_text()).items()):
        os.chmod(root / rel, mode & 0o7777)


def mode_mismatches(tree, modes):
    """Paths whose extracted type or mode differs from the image (symlink modes are not kept)."""
    bad = sorted(tree.keys() ^ modes.keys())
    for p in sorted(tree.keys() & modes.keys()):
        if 'link' in tree[p]:
            if not stat.S_ISLNK(modes[p]):
                bad.append(p)
        elif tree[p]['mode'] != modes[p]:
            bad.append(p)
    return bad

CONTROL_BACKEND = 'usr/local/lib/lumenos-control/updates-backend.json'
# The control backend (services/lumenos-control/server/stage-control.py) pins the OS updater
# and control-block tool it may run; the slot installs them only here, after the image's
# own pin check, so the slot must carry exactly the pinned bytes.
CONTROL_OS_PINS = (('updater', 'usr/local/sbin/lumenos-os-update'), ('abctl', 'usr/local/sbin/lumenos-abctl'))


def control_pin_mismatches(read):
    """[] if the control backend's os pins match the slot files; read(rel) -> bytes or None."""
    raw = read(CONTROL_BACKEND)
    if raw is None:
        return None
    pins = (json.loads(raw).get('os') or {})
    bad = []
    for key, rel in CONTROL_OS_PINS:
        data = read(rel)
        pin = pins.get(key) or {}
        if data is None or pin.get('bytes') != len(data) or pin.get('sha256') != hashlib.sha256(data).hexdigest():
            bad.append(rel)
    return bad


def check_control_pins(root):
    root = Path(root)
    read = lambda rel: (root / rel).read_bytes() if (root / rel).is_file() and not (root / rel).is_symlink() else None
    bad = control_pin_mismatches(read)
    if bad:
        raise SystemExit('slot files differ from the control backend os pins: %s' % ', '.join(bad))
    return bad


def adapt(root, kdist, kver):
    """Runs under fakeroot."""
    root, kdist = Path(root), Path(kdist)
    modules = root / ('usr/lib/modules' if (root / 'lib').is_symlink() else 'lib/modules')
    for old in modules.iterdir():
        shutil.rmtree(old)
    shutil.copytree(kdist / 'modules/lib/modules' / kver, modules / kver, symlinks=True)
    for source, rel, mode in ((kdist / 'mirror-buttond', 'usr/local/sbin/mirror-buttond', 0o755),
                              (kdist / f'modules/lib/modules/{kver}/extra/mirror_reset_now.ko',
                               'usr/local/lib/mirror-reboot/mirror_reset_now.ko', 0o644)):
        shutil.copyfile(source, root / rel)
        (root / rel).chmod(mode)
    for directory, dirs, files in os.walk(modules / kver):
        for name in dirs + files:
            os.lchown(os.path.join(directory, name), 0, 0)
    os.lchown(modules / kver, 0, 0)
    fstab = root / 'etc/fstab'
    fstab.write_text(FSTAB)
    for path in ('lumenos', 'lumenos/userdata'):
        (root / path).mkdir(mode=0o755, exist_ok=True)
        os.chown(root / path, 0, 0)
    for source, rel, mode in AB_FILES:
        target = root / rel
        for parent in reversed(Path(rel).parents[:-1]):
            if not (root / parent).is_dir():
                (root / parent).mkdir(mode=0o755)
                os.chown(root / parent, 0, 0)
        shutil.copyfile(REPO / source, target)
        os.chown(target, 0, 0)
        target.chmod(mode)
    for wants, unit in (('timers.target', 'lumenos-os-update.timer'),
                        ('multi-user.target', 'lumenos-boot-ok.service')):
        directory = root / 'etc/systemd/system' / (wants + '.wants')
        if not directory.is_dir():
            directory.mkdir(mode=0o755)
            os.chown(directory, 0, 0)
        link = directory / unit
        if not os.path.lexists(link):
            link.symlink_to('/etc/systemd/system/' + unit)
            os.lchown(link, 0, 0)
    marker = root / 'usr/share/lumenos/layout'
    marker.write_text(LAYOUT + '\n')
    os.chown(marker, 0, 0)
    marker.chmod(0o644)
    check_control_pins(root)


def pseudo_file(xattrs, path):
    with open(path, 'w') as out:
        for name, attrs in sorted(xattrs.items()):
            if any(c.isspace() for c in name):
                raise ValueError('xattr path with whitespace: %r' % name)
            for key, value in sorted(attrs.items()):
                out.write('%s x %s=0x%s\n' % (name, key, value))


def main(argv=None):
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == '_modes':
        restore_special_modes(*sys.argv[2:4])
        return 0
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == '_adapt':
        adapt(*sys.argv[2:5])
        return 0
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == '_readback':
        # One fakeroot session: fakeroot keeps faked xattrs in memory only, not in its state file.
        image, root = sys.argv[2], Path(sys.argv[3])
        subprocess.run(['unsquashfs', '-q', '-no-progress', '-d', str(root), image], check=True,
                       stdout=subprocess.DEVNULL)
        tree = capture(root)
        got = {}
        for name, row in tree.items():
            if 'link' in row:
                continue
            for key in os.listxattr(root / name, follow_symlinks=False):
                got.setdefault(name, {})[key] = os.getxattr(root / name, key, follow_symlinks=False).hex()
        print(json.dumps({'tree': tree, 'xattrs': got}, sort_keys=True))
        return 0
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('rootfs', 'rootfs-sha256', 'kernel-dist', 'tag', 'out'):
        ap.add_argument('--' + name, required=True)
    ap.add_argument('--version', help='OS release version (semver) recorded in slot.json; the factory '
                                      'slot\'s identity for the first update\'s downgrade guard')
    a = ap.parse_args(argv)
    if a.version is not None and not VERSION.fullmatch(a.version):
        raise SystemExit('--version must be MAJOR.MINOR.PATCH[-PRERELEASE]: %r' % a.version)
    out = Path(a.out)
    out.mkdir()   # must be new
    work = out / '.work'
    work.mkdir()
    kdist = Path(a.kernel_dist)
    kver = (kdist / 'kernelrelease').read_text().strip()
    if not kver.endswith('-ab1'):
        raise SystemExit('kernel %s is not an ab1-profile build' % kver)

    image = Path(a.rootfs)
    if image.suffix == '.xz':
        plain = work / 'rootfs.img'
        with lzma.open(image) as src, open(plain, 'xb') as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        image = plain
    if sha(image) != a.rootfs_sha256:
        raise SystemExit('root image sha256 mismatch')

    state, stage = work / 'fakeroot.state', work / 'stage'
    stage.mkdir()
    in_fakeroot(state, DEBUGFS, '-R', f'rdump / {stage}', image, save=True, log=work / 'extract.log')
    before = json.loads(in_fakeroot(state, sys.executable, '-I', D.__file__, '_capture', stage,
                                    capture_output=True).stdout)
    xattrs = read_xattrs(image, sorted(before))
    modes = read_modes(image, [''] + sorted(p for p, r in before.items()
                                            if 'link' not in r and stat.S_ISDIR(r['mode'])))
    special = {p: m for p, m in modes.items() if not stat.S_ISLNK(m) and m & 0o7000}
    (work / 'special-modes.json').write_text(json.dumps(special, sort_keys=True))
    in_fakeroot(state, sys.executable, '-I', __file__, '_modes', stage, work / 'special-modes.json', save=True)
    before = json.loads(in_fakeroot(state, sys.executable, '-I', D.__file__, '_capture', stage,
                                    capture_output=True).stdout)
    bad = mode_mismatches(before, modes)
    if bad:
        raise SystemExit('extracted tree differs from the image modes at %d paths, e.g. %s' % (len(bad), bad[:5]))
    in_fakeroot(state, sys.executable, '-I', __file__, '_adapt', stage, kdist, kver, save=True)
    tree = json.loads(in_fakeroot(state, sys.executable, '-I', D.__file__, '_capture', stage,
                                  capture_output=True).stdout)
    xattrs = {p: v for p, v in xattrs.items() if p in tree}
    pseudo = work / 'xattrs.pseudo'
    pseudo_file(xattrs, pseudo)
    root_img = out / 'root.img'
    in_fakeroot(state, 'mksquashfs', stage, root_img, '-comp', 'zstd', '-noappend', '-quiet',
                '-no-progress', '-mkfs-time', str(D.EPOCH), '-pf', pseudo, log=work / 'mksquashfs.log')

    back = json.loads(run('fakeroot', '--', sys.executable, '-I', __file__, '_readback', root_img,
                          work / 'readback', capture_output=True).stdout)
    got, got_x = back['tree'], back['xattrs']
    bad = sorted(p for p in tree.keys() | got.keys() if tree.get(p) != got.get(p))
    if bad:
        raise SystemExit('root.img differs from the adapted tree at %d paths, e.g. %s' % (len(bad), bad[:5]))
    if got_x != xattrs:
        raise SystemExit('root.img xattrs differ: want %s got %s' % (xattrs, got_x))

    shutil.copyfile(kdist / 'Image', out / 'Image')
    shutil.copyfile(kdist / 'imx8mm-mirror.dtb', out / 'imx8mm-mirror.dtb')
    I.main(['--out', str(out / 'initrd')])
    files = {name: {'sha256': sha(out / name), 'bytes': (out / name).stat().st_size}
             for name in ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')}
    slot = {'schema': 1, 'layout': LAYOUT, 'tag': a.tag, 'kernel_release': kver,
            'source_rootfs_sha256': a.rootfs_sha256, 'files': files,
            'root_paths': len(tree), 'xattrs': xattrs, **({'version': a.version} if a.version else {}),
            'source_commit': run('git', '-C', REPO, 'rev-parse', 'HEAD', capture_output=True,
                                 text=True).stdout.strip()}
    (out / 'slot.json').write_text(json.dumps(slot, indent=2, sort_keys=True) + '\n')
    shutil.rmtree(work)
    print(json.dumps({'out': str(out), 'root_paths': len(tree), 'xattrs': len(xattrs),
                      **{k: v['bytes'] for k, v in files.items()}}, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
