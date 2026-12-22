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
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / 'services/lumenos-wakeword'
APP = 'opt/lumenos/wakeword'
FILES = {
    APP + '/lumenos-wakeword': ('lumenos-wakeword', 0o755),
    APP + '/lumenos-wakeword-data': ('lumenos-wakeword-data', 0o755),
    APP + '/lumenos-wakeword-bench': ('lumenos-wakeword-bench', 0o755),
    APP + '/README.md': ('README.md', 0o644),
    APP + '/models/models.lock.json': ('models.lock.json', 0o644),
    'usr/share/lumenos/wakeword/wakeword.example.json': ('wakeword.example.json', 0o644),
    'usr/share/lumenos/services/wakeword.json': ('registry/wakeword.json', 0o644),
    'usr/lib/sysusers.d/lumenos-wakeword.conf': ('lumenos-wakeword.sysusers', 0o644),
    'etc/systemd/system/lumenos-wakeword.service': ('lumenos-wakeword.service', 0o644),
}
for module in sorted((SRC / 'lumenos_wakeword').glob('*.py')):
    FILES[APP + '/lumenos_wakeword/' + module.name] = ('lumenos_wakeword/' + module.name, 0o644)
EXT = {'onnx': '.onnx', 'tflite': '.tflite'}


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


def write(root, name, data, mode):
    target = root / name
    for parent in reversed(target.parent.relative_to(root).parents):
        if (root / parent).is_symlink():
            raise PrepareError('destination has a symlink parent: %s' % parent)
    if target.parent.is_symlink() or target.is_symlink():
        raise PrepareError('destination symlink: %s' % name)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    target.write_bytes(data)
    target.chmod(mode)
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'mode': mode}


def install(root, models_source=None, runtimes=('onnx', 'tflite')):
    root = Path(root).resolve(strict=True)
    if root == Path('/'):
        raise PrepareError('staged root required, not /')
    lock = json.loads((SRC / 'models.lock.json').read_text())
    source = Path(models_source or lock['source_root'])
    records = {}
    for name, (rel, mode) in FILES.items():
        records[name] = dict(write(root, name, (SRC / rel).read_bytes(), mode), source='services/lumenos-wakeword/' + rel)
    for filename, entry in model_plan(lock, runtimes).items():
        data = (source / entry['source']).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if len(data) != entry['bytes'] or digest != entry['sha256']:
            raise PrepareError('model %s does not match models.lock.json (%d bytes, %s)' % (entry['source'], len(data), digest))
        records[APP + '/models/' + filename] = dict(write(root, APP + '/models/' + filename, data, 0o644),
                                                    source='models:' + entry['source'])
    for forbidden in ('etc/lumenos/wakeword.json', 'etc/lumenos/sensors/enable-wakeword'):
        if (root / forbidden).exists():
            raise PrepareError('%s must not be staged: the service ships off' % forbidden)
    return {'schema': 1, 'component': 'lumenos-wakeword', 'state': 'installed-off', 'files': records,
            'hardware_qualified': False, 'default_activation': 'off (needs /etc/lumenos/wakeword.json and the wakeword marker)',
            'runtime_packages': {'onnx': ['python3-numpy', 'python3-onnxruntime'],
                                 'tflite': ['python3-numpy', 'ai-edge-litert (PyPI, not in Debian)']},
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
