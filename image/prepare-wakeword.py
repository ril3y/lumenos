#!/usr/bin/env python3
"""Stage lumenos-wakeword into an image root (or an install tree), without running anything.

Models are not in git: they are copied from --models-source (default: models.lock.json's
source_root on zeus) and every byte is checked against the lock's size and sha256; any
mismatch aborts. Ships OFF: no /etc/lumenos/wakeword.json and no enable marker are created.

  python3 image/prepare-wakeword.py --root build/stage --receipt build/stage-wakeword.json
"""
import argparse
import hashlib
import json
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / 'services/lumenos-wakeword'
APP = 'opt/lumenos/wakeword'
FILES = {
    APP + '/lumenos-wakeword': ('lumenos-wakeword', 0o755),
    APP + '/lumenos-wakeword-data': ('lumenos-wakeword-data', 0o755),
    APP + '/lumenos-wakeword-bench': ('lumenos-wakeword-bench', 0o755),
    APP + '/README.md': ('README.md', 0o644),
    APP + '/INDICATOR-PROTOCOL.md': ('INDICATOR-PROTOCOL.md', 0o644),
    APP + '/models/models.lock.json': ('models.lock.json', 0o644),
    'usr/share/lumenos/wakeword/wakeword.example.json': ('wakeword.example.json', 0o644),
    'usr/lib/sysusers.d/lumenos-wakeword.conf': ('lumenos-wakeword.sysusers', 0o644),
    'etc/systemd/system/lumenos-wakeword.service': ('lumenos-wakeword.service', 0o644),
}
for module in sorted((SRC / 'lumenos_wakeword').glob('*.py')):
    FILES[APP + '/lumenos_wakeword/' + module.name] = ('lumenos_wakeword/' + module.name, 0o644)
EXT = {'onnx': '.onnx', 'tflite': '.tflite'}
REQUIRED = REPO / 'image/required-wakeword-packages.txt'
# Control owns usr/share/lumenos/services/wakeword.json (stage-control.py REGISTRY); this
# component must not write or claim it in its receipt.
FORBIDDEN = ('etc/lumenos/wakeword.json', 'etc/lumenos/sensors/enable-wakeword')
CONTROL_OWNED = ('usr/share/lumenos/services/wakeword.json',)


class PrepareError(Exception):
    pass


def model_plan(lock, runtimes):
    plan = {}
    for runtime in runtimes:
        for name, entry in lock['feature_models'].items():
            plan[name + EXT[runtime]] = entry[runtime]
        for name, entry in lock['wakeword_models'].items():
            plan[name + EXT[runtime]] = entry[runtime]
    return plan


def _check_parents(root, name):
    target = root / name
    for parent in reversed(target.parent.relative_to(root).parents):
        if (root / parent).is_symlink():
            raise PrepareError('destination has a symlink parent: %s' % parent)
    if target.parent.is_symlink():
        raise PrepareError('destination parent symlink: %s' % name)


def _write_new(root, name, data, mode):
    """Exclusive create, never through a symlink; never overwrites."""
    _check_parents(root, name)
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    _check_parents(root, name)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'mode': mode}


def installed_packages(root):
    """Versions of the required runtime packages in a staged root's dpkg status, if any."""
    status = root / 'var/lib/dpkg/status'
    wanted = [l.split()[0] for l in REQUIRED.read_text().splitlines() if l.strip() and not l.startswith('#')]
    if not status.is_file():
        return {'checked': False, 'required': wanted}
    found, pkg, ok = {}, None, False
    for line in status.read_text(errors='replace').splitlines() + ['']:
        if line.startswith('Package: '):
            pkg, ok = line[9:].strip(), False
        elif line.startswith('Status: '):
            ok = line.strip().endswith('install ok installed')
        elif line.startswith('Version: ') and pkg in wanted and ok:
            found[pkg] = line[9:].strip()
    return {'checked': True, 'required': wanted, 'installed': found, 'missing': [p for p in wanted if p not in found]}


def install(root, models_source=None, runtimes=('onnx', 'tflite')):
    """Preflight everything (sources, model bytes, forbidden/existing paths) before the first
    write; then create every file exclusively; on any failure remove what was written."""
    root = Path(root).resolve(strict=True)
    if root == Path('/'):
        raise PrepareError('staged root required, not /')
    lock = json.loads((SRC / 'models.lock.json').read_text())
    source = Path(models_source or lock['source_root'])
    planned = {}
    for name, (rel, mode) in FILES.items():
        planned[name] = ((SRC / rel).read_bytes(), mode, 'services/lumenos-wakeword/' + rel)
    for filename, entry in model_plan(lock, runtimes).items():
        data = (source / entry['source']).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if len(data) != entry['bytes'] or digest != entry['sha256']:
            raise PrepareError('model %s does not match models.lock.json (%d bytes, %s)' % (entry['source'], len(data), digest))
        planned[APP + '/models/' + filename] = (data, 0o644, 'models:' + entry['source'])
    for forbidden in FORBIDDEN:
        if os.path.lexists(root / forbidden):
            raise PrepareError('%s must not be staged: the service ships off' % forbidden)
    for name in planned:
        _check_parents(root, name)
        if os.path.lexists(root / name):
            raise PrepareError('%s already exists in the stage; refusing to overwrite' % name)
    written, records = [], {}
    try:
        for name, (data, mode, origin) in planned.items():
            records[name] = dict(_write_new(root, name, data, mode), source=origin)
            written.append(root / name)
    except BaseException:
        for path in written:
            try:
                path.unlink()
            except OSError:
                pass
        raise
    return {'schema': 1, 'component': 'lumenos-wakeword', 'state': 'installed-off', 'files': records,
            'hardware_qualified': False, 'default_activation': 'off (needs /etc/lumenos/wakeword.json and the wakeword marker)',
            'runtime_packages': installed_packages(root), 'runtime_packages_list': 'image/required-wakeword-packages.txt',
            'scope': 'packaged only; no microphone, service or network operations'}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--receipt', type=Path, required=True)
    p.add_argument('--models-source', type=Path)
    p.add_argument('--runtime', action='append', choices=('onnx', 'tflite'))
    args = p.parse_args()
    receipt = install(args.root, args.models_source, tuple(args.runtime or ('onnx', 'tflite')))
    args.receipt.write_text(json.dumps(receipt, sort_keys=True, indent=2) + '\n')
