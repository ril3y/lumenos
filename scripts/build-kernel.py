#!/usr/bin/env python3
"""Build a pinned Mirror kernel, DTB and matching modules in a fresh workspace.

No target hardware is used. --prepare-only checks locked sources/patches/DTS;
--dt-only additionally configures and compiles the DTB for offline review.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))
# Hyphenated checker is also a standalone CLI; share its validated config reader.
import importlib.util
spec = importlib.util.spec_from_file_location('kernel_checks', REPO / 'scripts/check-kernel-build.py')
checks = importlib.util.module_from_spec(spec); spec.loader.exec_module(checks)


def run(args, env=None, capture=False):
    print('+', ' '.join(map(str, args)), flush=True)
    return subprocess.run(list(map(str, args)), check=True, env=env, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')


def verify_inputs(repo, lock):
    for name, want in lock['inputs'].items():
        path = repo / name
        checks.require(not path.is_symlink() and path.is_file() and
                       path.resolve().is_relative_to(repo.resolve()), f'unsafe/missing locked input {name}')
        checks.require(checks.digest(path) == want, f'locked input changed: {name}')
    series = (repo / 'kernel/patches/series').read_text().splitlines()
    checks.require(len(series) == 9 and len(set(series)) == 9, 'need exact nine-patch series')
    checks.require(all(re.fullmatch(r'[0-9]{4}-[A-Za-z0-9_-]+\.patch', n) for n in series), 'invalid patch name')
    checks.require({f'kernel/patches/{n}' for n in series} ==
                   {n for n in lock['inputs'] if n.startswith('kernel/patches/') and n.endswith('.patch')},
                   'patch series and lock disagree')
    return series


def fetch(item, cache, offline):
    path = cache / item['archive']
    if not path.exists():
        checks.require(not offline, f'offline source cache missing {path.name}')
        tmp = path.with_suffix(path.suffix + '.download')
        with urllib.request.urlopen(item['url'], timeout=120) as src, tmp.open('xb') as dst:
            shutil.copyfileobj(src, dst)
        checks.require(checks.digest(tmp) == item['sha256'], f'source digest mismatch {path.name}')
        os.replace(tmp, path)
    checks.require(not path.is_symlink() and checks.digest(path) == item['sha256'],
                   f'source digest mismatch {path.name}')
    return path


def unpack(archive, destination):
    destination.mkdir()
    with tarfile.open(archive) as tar:
        # Trusted pinned archives still receive containment/link filtering.
        tar.extractall(destination, filter='data')
    children = list(destination.iterdir())
    checks.require(len(children) == 1 and children[0].is_dir() and not children[0].is_symlink(),
                   'archive must contain exactly one source directory')
    return children[0]


def apply_patch(source, patch):
    # patch operates relative to this exact tree even when WORK is inside the
    # outer project checkout; git apply could discover that parent repository.
    base = ['patch', '--directory', source, '--batch', '--forward', '--fuzz=0',
            '--no-backup-if-mismatch', '-p1', '-i', patch]
    run([*base, '--dry-run'])
    run(base)


def configure_text(base, required, profile):
    values = checks.config_values(base)
    values.update(checks.config_values(required))
    values.update(CONFIG_LOCALVERSION=json.dumps(profile['localversion']),
                  CONFIG_CMA_SIZE_MBYTES=str(profile.get('cma_fallback_mib', profile['cma_mib'])))
    values.update(checks.profile_config(profile))
    return ''.join(f'# {k} is not set\n' if v == 'n' else f'{k}={v}\n' for k, v in sorted(values.items()))


def config_diff(before_text, after_text):
    before, after = checks.config_values(before_text), checks.config_values(after_text)
    return {key: [before.get(key), after.get(key)] for key in sorted(before.keys() | after.keys())
            if before.get(key) != after.get(key)}


def apply_profile(dts, profile):
    """Canonical board source is unchanged; only the named dynamic pool varies."""
    text = dts.read_text()
    checks.require(text.count('size = <0 0x8000000>;') == 1, 'baseline CMA source changed')
    text += ('\n/* Generated build profile: dynamic pool; no geometry/rotation change. */\n'
             '&{/reserved-memory/linux,cma} {\n'
             f'\tsize = <0 0x{profile["cma_mib"] * 1024**2:x}>;\n'
             '};\n')
    dts.write_text(text)


def compiler_identity(prefix, lock):
    got = {}
    commands = {'gcc': [prefix + 'gcc', '--version'],
                'gcc_version': [prefix + 'gcc', '-dumpfullversion'],
                'target': [prefix + 'gcc', '-dumpmachine'],
                'ld': [prefix + 'ld', '--version'], 'make': ['make', '--version'],
                'bison': ['bison', '--version'], 'flex': ['flex', '--version'],
                'dtc': ['dtc', '--version'], 'python': [sys.executable, '--version']}
    for name, cmd in commands.items():
        got[name] = run(cmd, capture=True).splitlines()[0].strip()
    checks.require(got['gcc_version'] == lock['gcc_version'] and got['target'] == lock['target'],
                   'cross GCC version/target differs from lock; use reviewed toolchain')
    checks.require(re.search(r'\b' + re.escape(lock['binutils_version']) + r'$', got['ld']),
                   'binutils version differs from lock')
    for name in ('gcc', 'ld'):
        got[name + '_binary_sha256'] = checks.digest(shutil.which(prefix + name))
    return got


def deterministic_archive(source, destination, epoch):
    """Sorted, fixed owners/mtime and no gzip timestamp; no checkout paths."""
    import gzip
    with destination.open('xb') as raw, gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=epoch) as gz:
        with tarfile.open(fileobj=gz, mode='w', format=tarfile.GNU_FORMAT) as tar:
            for path in sorted(source.rglob('*')):
                info = tar.gettarinfo(path, arcname=str(path.relative_to(source)))
                info.uid = info.gid = 0; info.uname = info.gname = ''; info.mtime = epoch
                if info.isfile():
                    with path.open('rb') as stream:
                        tar.addfile(info, stream)
                else:
                    tar.addfile(info)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True, help='must not already exist')
    parser.add_argument('--cache', type=Path, default=REPO / 'build/cache')
    parser.add_argument('--profile', default='mirror-cma256')
    parser.add_argument('--offline', action='store_true')
    phases = parser.add_mutually_exclusive_group()
    phases.add_argument('--prepare-only', action='store_true')
    phases.add_argument('--dt-only', action='store_true')
    parser.add_argument('--jobs', type=int, default=min(os.cpu_count() or 1, 16))
    args = parser.parse_args()
    checks.require(args.jobs > 0, 'jobs must be positive')
    checks.require(os.environ.get('ARCH', 'arm64') == 'arm64', 'only ARCH=arm64 supported')
    lock_path = REPO / 'build/locks/kernel-sources.json'
    lock = json.loads(lock_path.read_text())
    series = verify_inputs(REPO, lock)
    profiles = json.loads((REPO / 'kernel/config/profiles.json').read_text())
    profile = profiles['profiles'][args.profile]
    work = args.work.resolve(); work.mkdir(parents=True, exist_ok=False)
    cache = args.cache.resolve(); cache.mkdir(parents=True, exist_ok=True)
    source = unpack(fetch(lock['kernel'], cache, args.offline), work / 'linux-source')
    loop = unpack(fetch(lock['v4l2loopback'], cache, args.offline), work / 'loopback-source')
    for patch in series:
        path = REPO / 'kernel/patches' / patch
        apply_patch(source, path)
    board = source / 'arch/arm64/boot/dts/freescale/imx8mm-mirror.dts'
    checks.require(board.read_bytes() == (REPO / 'kernel/imx8mm-mirror.dts').read_bytes(),
                   'patched DTS differs from canonical repo DTS; reconcile explicitly')
    # Historical patch0002 created .config. Fresh O= builds must not inherit it.
    checks.require((source / '.config').is_file(), 'historical patch config missing')
    (source / '.config').unlink()
    apply_profile(board, profile)
    apply_patch(loop, REPO / 'kernel/v4l2loopback-0.13.2-mirror.patch')
    out = work / 'obj'; out.mkdir()
    wanted = configure_text((REPO / 'kernel/kernel.config').read_text(),
                            (REPO / 'kernel/config/mirror-required.config').read_text(), profile)
    (out / '.config').write_text(wanted)
    manifest = {'schema': 1, 'profile': args.profile, 'inputs': lock,
                'source_lock_sha256': checks.digest(lock_path),
                'board_profile_sha256': checks.digest(board), 'state': 'prepared',
                'hardware_qualified': False, 'byte_reproducibility': 'not yet compared'}
    write_json(work / 'build-state.json', manifest)
    if args.prepare_only:
        print('PREPARED: exact sources/patches/canonical DTS and config; no compile'); return
    prefix = os.environ.get('CROSS_COMPILE', 'aarch64-linux-gnu-')
    manifest['toolchain'] = compiler_identity(prefix, lock['toolchain'])
    epoch = lock['source_date_epoch']
    env = os.environ.copy()
    for key in ('KCONFIG_ALLCONFIG', 'KCONFIG_CONFIG', 'KBUILD_OUTPUT', 'KBUILD_EXTRA_SYMBOLS',
                'KCFLAGS', 'KAFLAGS', 'KCPPFLAGS', 'CFLAGS_MODULE', 'LDFLAGS_MODULE', 'LOCALVERSION'):
        env.pop(key, None)
    mapped = f'-fdebug-prefix-map={work}=/build -ffile-prefix-map={work}=/build'
    env.update(ARCH='arm64', CROSS_COMPILE=prefix, LOCALVERSION='', LC_ALL='C', TZ='UTC',
               SOURCE_DATE_EPOCH=str(epoch), KBUILD_BUILD_USER='lumenos',
               KBUILD_BUILD_HOST='builder', KBUILD_BUILD_VERSION='1',
               KBUILD_BUILD_TIMESTAMP=datetime.fromtimestamp(epoch, timezone.utc).strftime('%a %b %d %H:%M:%S UTC %Y'),
               KCFLAGS=mapped, KAFLAGS=mapped)
    make = ['make', '-C', source, f'O={out}']
    run([*make, 'olddefconfig'], env)
    checks.check_config((out / '.config').read_text(), (REPO / 'kernel/config/mirror-required.config').read_text(), profile)
    release = run([*make, '-s', '--no-print-directory', 'kernelrelease'], env, capture=True).strip()
    checks.require(release == lock['kernel']['version'] + profile['localversion'], 'unexpected kernelrelease')
    dt_target = 'freescale/imx8mm-mirror.dtb'
    targets = [dt_target] if args.dt_only else ['Image', 'modules', dt_target]
    run([*make, f'-j{args.jobs}', *targets], env)
    dtb = out / 'arch/arm64/boot/dts' / dt_target
    checks.check_dt(checks.parse_fdt(dtb.read_bytes()), profile)
    if args.dt_only:
        manifest.update(state='dt-checked', kernelrelease=release, dtb_sha256=checks.digest(dtb))
        write_json(work / 'build-state.json', manifest)
        print('PASS configured DTB; no kernel or modules compiled'); return
    stage = work / 'dist'; stage.mkdir()
    modules_root = stage / 'modules'; modules_root.mkdir()
    run([*make, f'INSTALL_MOD_PATH={modules_root}', 'INSTALL_MOD_STRIP=1', 'DEPMOD=true', 'modules_install'], env)
    reset = work / 'mirror-reboot'; shutil.copytree(REPO / 'tools/mirror-reboot', reset)
    for module in (loop, reset):
        run([*make, f'M={module}', f'-j{args.jobs}', 'modules'], env)
    extra = modules_root / 'lib/modules' / release / 'extra'; extra.mkdir(exist_ok=True)
    for module in (loop / 'v4l2loopback.ko', reset / 'mirror_reset_now.ko'):
        shutil.copy2(module, extra)
        run([prefix + 'strip', '--strip-debug', extra / module.name], env)
    for name in ('build', 'source'):
        (modules_root / 'lib/modules' / release / name).unlink(missing_ok=True)
    depmod = shutil.which('depmod') or '/usr/sbin/depmod'
    run([depmod, '-b', modules_root, release], env)
    shutil.copy2(out / 'arch/arm64/boot/Image', stage / 'Image')
    shutil.copy2(dtb, stage / 'imx8mm-mirror.dtb')
    shutil.copy2(out / '.config', stage / 'config')
    (stage / 'kernelrelease').write_text(release + '\n')
    write_json(stage / 'config-diff.json', config_diff(wanted, (out / '.config').read_text()))
    run([prefix + 'gcc', '-O2', '-Wall', '-Wextra', mapped, '-o', stage / 'mirror-buttond',
         REPO / 'tools/mirror-buttond/mirror-buttond.c'], env)
    run([sys.executable, REPO / 'scripts/check-kernel-build.py', '--directory', stage,
         '--profile', args.profile], env)
    deterministic_archive(modules_root / 'lib/modules', stage / f'modules-{release}.tar.gz', epoch)
    shutil.copytree(source / 'LICENSES', stage / 'LICENSES')
    shutil.copy2(source / 'COPYING', stage / 'COPYING')
    manifest.update(state='compiled-and-offline-checked', kernelrelease=release,
                    artifacts={str(p.relative_to(stage)): checks.digest(p)
                               for p in sorted(stage.rglob('*')) if p.is_file()})
    write_json(stage / 'kernel-build.json', manifest)
    (stage / 'SHA256SUMS').write_text(''.join(f'{checks.digest(p)}  {p.name}\n'
        for p in sorted(stage.iterdir()) if p.is_file() and p.name != 'SHA256SUMS'))
    print(f'SOURCE BUILD READY: {stage}; board qualification pending')


if __name__ == '__main__':
    try:
        main()
    except (checks.Invalid, OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit('BUILD REFUSED/INCOMPLETE: ' + str(error))
