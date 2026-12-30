#!/usr/bin/env python3
"""Prepare pinned source, apply exact patch and run host-only models; no install/activation.

Requires local source archives; never fetches packages or installs host dependencies.
--full-build is compile-only, uses Meson --wrap-mode=nofallback, and never runs Weston.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import shlex
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parent

def sha(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()

def command(argv, *, cwd=None):
    print('+', ' '.join(str(v) for v in argv), flush=True)
    subprocess.run([str(v) for v in argv], cwd=cwd, check=True)

def pc(option, names):
    return subprocess.run(['pkg-config', option, *names], check=True, capture_output=True, text=True).stdout.split()

def prepare(upstream, debian, out):
    lock = json.loads((ROOT / 'source-lock.json').read_text())
    for path, name in ((upstream, 'upstream'), (debian, 'debian')):
        if not path.is_file() or path.is_symlink() or sha(path) != lock['archives'][name]['sha256']:
            raise ValueError('pinned ' + name + ' archive differs')
    for name, digest in lock['payloads'].items():
        if sha(ROOT / name) != digest:
            raise ValueError('reviewed witness payload differs: ' + name)
    if out.exists() or out.is_symlink():
        raise ValueError('work directory must not exist')
    out.mkdir(parents=True)
    for archive in (upstream, debian):
        with tarfile.open(archive) as tar:
            tar.extractall(out if archive == upstream else out / 'weston-14.0.2', filter='data')
    source = out / 'weston-14.0.2'
    if (source / 'debian/patches').exists():
        raise ValueError('unexpected Debian patch series requires renewed source review')
    for name, digest in lock['source_files'].items():
        if sha(source / name) != digest:
            raise ValueError('pinned private source differs: ' + name)
    command(['patch', '--batch', '--fuzz=0', '-p1', '-i', ROOT / 'patches/0001-frozen-atomic-scene.patch'], cwd=source)
    copies = {'witness-abi.h':'libweston/lumenos-witness/witness-abi.h',
              'witness-core.c':'libweston/lumenos-witness/witness-core.c',
              'surface-commit.h':'libweston/lumenos-witness/surface-commit.h',
              'backend-hook.h':'libweston/backend-drm/lumenos-witness.h',
              'module.c':'frontend/lumenos-witness.c'}
    for name, target in copies.items():
        path = source / target
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_symlink():
            raise ValueError('source copy target already exists: ' + target)
        shutil.copyfile(ROOT / name, path)
    return source, lock

def host_models(source, work):
    flags = ['-D_POSIX_C_SOURCE=200809L', '-std=gnu99', '-Wall', '-Wextra', '-Wpedantic', '-Werror',
             '-fsanitize=address,undefined', '-fno-omit-frame-pointer']
    command(['cc', *flags, '-DLWW_TESTING=1', '-I'+str(ROOT), ROOT/'witness-core.c', ROOT/'tests/core-test.c', '-o', work/'core-test'])
    command([work/'core-test'])
    names = ['wayland-server', 'pixman-1', 'xkbcommon']
    inc = [*pc('--cflags', names), '-isystem', str(source), '-isystem', str(source/'include'), '-I'+str(ROOT)]
    command(['cc', *flags, '-fPIC', '-DLWW_NO_COOKIE=1', *inc, '-c', ROOT/'module.c', '-o', work/'module.o'])
    command(['cc', *flags, '-DLWW_NO_COOKIE=1', '-ffunction-sections', '-fdata-sections', *inc,
             ROOT/'tests/module-test.c', ROOT/'witness-core.c', '-Wl,--gc-sections', *pc('--libs',names), '-o', work/'module-test'])
    command([work/'module-test'])
    probe = work/'abi-probe.c'
    probe.write_text('#include <stdio.h>\n#include <stddef.h>\n#include "libweston/libweston-internal.h"\n#include "witness-abi.h"\nint main(void){printf("{\\"scene\\":%zu,\\"api\\":%zu,\\"weston_output\\":%zu,\\"paint_node\\":%zu,\\"paint_node_visible_offset\\":%zu}\\n",sizeof(struct lww_scene),sizeof(struct lww_api),sizeof(struct weston_output),sizeof(struct weston_paint_node),offsetof(struct weston_paint_node,visible));return 0;}\n')
    command(['cc', *flags, *inc, probe, '-o', work/'abi-probe'])
    abi = subprocess.run([str(work/'abi-probe')],check=True,capture_output=True,text=True).stdout
    return {'private_header_host_abi':json.loads(abi), 'pkg_config_versions':dict((n,pc('--modversion',[n])) for n in names)}

def missing_build_dependencies():
    names = ['wayland-server','wayland-client','pixman-1','libdrm','libudev','libinput','libevdev','xkbcommon','gbm','egl','libdisplay-info','libseat']
    missing = [n for n in names if subprocess.run(['pkg-config','--exists',n],capture_output=True).returncode]
    missing += [n for n in ['meson','ninja'] if not shutil.which(n)]
    return missing

def full_build(source, work):
    missing = missing_build_dependencies()
    if missing:
        return {'compiled':False,'missing_dependencies':missing,'reason':'no global/local package installation or network fallback attempted'}
    disabled = ['backend-drm-screencast-vaapi','backend-headless','backend-pipewire','backend-rdp','backend-vnc','backend-wayland','backend-x11','xwayland','screenshare','systemd','remoting','pipewire','shell-desktop','shell-fullscreen','shell-ivi','demo-clients','wcap-decode','tests','doc','color-management-lcms','image-jpeg','image-webp']
    options = ['-D'+n+'=false' for n in disabled]
    command(['meson','setup','--wrap-mode=nofallback',work/'build',source,*options,'-Dsimple-clients=[]','-Dtools=[]'])
    command(['ninja','-C',work/'build'])
    # Reuse the exact generated backend compiler configuration, but include the
    # real patched kms.c in a host-only callback harness. Unused hardware paths
    # are discarded; the terminal update_complete call is explicitly a spy.
    commands = json.loads((work/'build/compile_commands.json').read_text())
    kms = next(row for row in commands if row['file'].endswith('/kms.c'))
    compiler = shlex.split(kms['command'])
    compiler = compiler[:compiler.index('-MD')]
    for name, extra in [('normal', []), ('sanitized', ['-fsanitize=address,undefined', '-fno-omit-frame-pointer'])]:
        executable = work/('atomic-handler-'+name)
        command([*compiler, *extra, '-ffunction-sections', '-fdata-sections', '-I'+str(ROOT),
                 ROOT/'tests/atomic-handler-test.c', ROOT/'witness-core.c',
                 '-Wl,--gc-sections', *pc('--libs',['wayland-server','pixman-1']), '-o', executable], cwd=work/'build')
        command([executable])
    return {'compiled':True,'target_execution':False,
            'atomic_callback_harness': ['normal', 'ASan/UBSan'],
            'terminal_update_complete': 'spy; real drm.c separately compiled and linked'}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--upstream-tar',required=True,type=Path);p.add_argument('--debian-tar',required=True,type=Path)
    p.add_argument('--work',required=True,type=Path);p.add_argument('--full-build',action='store_true')
    args=p.parse_args();source,lock=prepare(args.upstream_tar,args.debian_tar,args.work)
    evidence=host_models(source,args.work)
    evidence.update({'schema':1,'source_package':lock['source_package'],'source_lock_sha256':sha(ROOT/'source-lock.json'),
                     'target_execution':False,'weston_executed':False,'hardware_qualified':False,
                     'full_backend':full_build(source,args.work) if args.full_build else {'compiled':False,'not_requested':True}})
    (args.work/'report.json').write_text(json.dumps(evidence,sort_keys=True,indent=2)+'\n')
    print(json.dumps(evidence,sort_keys=True,indent=2))
    return 3 if args.full_build and not evidence["full_backend"]["compiled"] else 0
if __name__=='__main__':
    raise SystemExit(main())
