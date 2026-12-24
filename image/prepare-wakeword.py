#!/usr/bin/env python3
"""Stage lumenos-wakeword into an image root (or an install tree), without running anything.

Models are not in git: they are copied from --models-source (default: models.lock.json's
source_root on zeus; image/build-image.sh never uses that default and requires an explicit
LUMENOS_WAKEWORD_MODELS / --wakeword-models) and every byte is checked against the lock's
size and sha256; any mismatch or missing file aborts. Ships OFF: no /etc/lumenos/wakeword.json,
no enable marker, no microphone allow gate and no boot link are created.

  python3 image/prepare-wakeword.py --root build/stage --receipt build/stage-wakeword.json
  python3 image/prepare-wakeword.py --verify-models --models-source DIR --runtime onnx
"""
import argparse
import hashlib
import importlib.util
import json
import os
import stat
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
# Default-deny microphone gate (control's PrivacyPolicy; the unit's privacy drop-in requires it).
MIC_GATE = 'etc/lumenos/privacy/microphone-allowed'
UNIT_NAME = 'lumenos-wakeword.service'
UNIT_PATH = 'etc/systemd/system/' + UNIT_NAME
UNIT_GATES = ('ConditionPathExists=/etc/lumenos/wakeword.json',
              'ConditionPathExists=/etc/lumenos/sensors/enable-wakeword')
PRIVACY_DROPIN = 'etc/systemd/system/' + UNIT_NAME + '.d/50-lumenos-privacy.conf'
STATE = 'installed-off'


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


def lock_bytes():
    return (SRC / 'models.lock.json').read_bytes()


def verify_models(source, runtimes, lock=None):
    """Read and hash-check every model the plan needs from source. Returns {filename: (bytes, entry)}.
    A missing file or any size/sha256 mismatch raises PrepareError: no partial model set."""
    lock = lock if lock is not None else json.loads(lock_bytes())
    source = Path(source)
    out = {}
    for filename, entry in model_plan(lock, runtimes).items():
        try:
            data = (source / entry['source']).read_bytes()
        except OSError as exc:
            raise PrepareError('model %s missing under %s (%s)' % (entry['source'], source, type(exc).__name__)) from None
        digest = hashlib.sha256(data).hexdigest()
        if len(data) != entry['bytes'] or digest != entry['sha256']:
            raise PrepareError('model %s does not match models.lock.json (%d bytes, %s)' % (entry['source'], len(data), digest))
        out[filename] = (data, entry)
    return out


def listening_policy():
    """The shipped code default and the shipped example must both require the protected
    indicator for listening (required_for_listening=true): enabling without a working
    adapter then fails closed (the daemon exits 3 before opening the microphone)."""
    spec = importlib.util.spec_from_file_location('wakeword_config_policy', SRC / 'lumenos_wakeword/config.py')
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    default = config.validate({})['indicator']['required_for_listening']
    example = config.loads((SRC / 'wakeword.example.json').read_bytes())['indicator']['required_for_listening']
    if default is not True or example is not True:
        raise PrepareError('required_for_listening must be true in the code default and the example')
    return True


def trusted_inventory(lock, runtimes):
    """{destination: (origin label, mode, bytes, sha256, canonical bytes or None)} from FILES,
    the canonical source tree and the models.lock.json pins -- never from a receipt."""
    out = {}
    for name, (rel, mode) in FILES.items():
        data = (SRC / rel).read_bytes()
        out[name] = ('services/lumenos-wakeword/' + rel, mode, len(data), hashlib.sha256(data).hexdigest(), data)
    for filename, entry in model_plan(lock, runtimes).items():
        out[APP + '/models/' + filename] = ('models:' + entry['source'], 0o644, entry['bytes'], entry['sha256'], None)
    return out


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
    missing = [p for p in [target.parent, *target.parent.parents] if p.is_relative_to(root) and not os.path.lexists(p)]
    for folder in reversed(missing):
        folder.mkdir(mode=0o755)
        os.chmod(folder, 0o755)                  # independent of the builder's umask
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
    raw_lock = lock_bytes()
    lock = json.loads(raw_lock)
    source = Path(models_source or lock['source_root'])
    requires_indicator = listening_policy()
    planned = {}
    for name, (rel, mode) in FILES.items():
        planned[name] = ((SRC / rel).read_bytes(), mode, 'services/lumenos-wakeword/' + rel)
    for filename, (data, entry) in verify_models(source, runtimes, lock).items():
        planned[APP + '/models/' + filename] = (data, 0o644, 'models:' + entry['source'])
    for forbidden in FORBIDDEN + (MIC_GATE,):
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
    return {'schema': 1, 'component': 'lumenos-wakeword', 'state': STATE, 'files': records,
            'hardware_qualified': False, 'default_activation': 'off (needs /etc/lumenos/wakeword.json and the wakeword marker)',
            'models_present': True, 'models_lock_sha256': hashlib.sha256(raw_lock).hexdigest(),
            'runtimes': list(runtimes),
            'listening_requires_indicator': requires_indicator,
            'microphone_default': 'deny', 'unit_enabled': False,
            'runtime_packages': installed_packages(root), 'runtime_packages_list': 'image/required-wakeword-packages.txt',
            'scope': 'packaged only; no microphone, service or network operations'}


def _wants_links(root):
    found = []
    for base in ('etc/systemd/system', 'usr/lib/systemd/system', 'lib/systemd/system'):
        folder = root / base
        if folder.is_dir() and not folder.is_symlink():
            found.extend(str(p.relative_to(root)) for p in folder.glob('*.wants/' + UNIT_NAME))
            found.extend(str(p.relative_to(root)) for p in folder.glob('*.requires/' + UNIT_NAME))
    return found


def validate(root, receipt, owner=0, require_privacy_dropin=True):
    """Offline check of a staged root against this component's receipt: installed but OFF.
    Every receipt file present as a regular, owner-owned, not group/other-writable file with
    the recorded bytes, sha256 and mode (also under non-writable directories); models present
    for every recorded runtime and the lock unchanged; unit gated and not enabled; no config,
    marker or microphone allow gate; listening requires the protected indicator."""
    root = Path(root).resolve(strict=True)
    if receipt.get('component') != 'lumenos-wakeword' or receipt.get('state') != STATE:
        raise ValueError('wakeword component must be installed-off')
    if receipt.get('models_present') is not True:
        raise ValueError('wakeword component staged without its models')
    if receipt.get('listening_requires_indicator') is not True or receipt.get('microphone_default') != 'deny' \
            or receipt.get('unit_enabled') is not False:
        raise ValueError('wakeword receipt does not record the default-deny, indicator-required policy')
    if receipt.get('models_lock_sha256') != hashlib.sha256(lock_bytes()).hexdigest():
        raise ValueError('wakeword models.lock.json differs from the receipt')
    lock = json.loads(lock_bytes())
    runtimes = receipt.get('runtimes') or []
    if not runtimes or any(r not in EXT for r in runtimes):
        raise ValueError('wakeword receipt runtimes invalid')
    # The receipt is a record, never an authority: what each destination must hold (origin
    # label, mode, exact bytes) comes from FILES / model_plan and the canonical source tree.
    inventory = trusted_inventory(lock, runtimes)
    files = receipt.get('files')
    if not isinstance(files, dict) or set(files) != set(inventory):
        raise ValueError('wakeword receipt file set differs from the component')
    for name, (origin, mode, size, digest, canonical) in inventory.items():
        record = files[name]
        if not isinstance(record, dict) or record.get('source') != origin:
            raise ValueError('wakeword receipt source label differs from the component: ' + name)
        if record.get('mode') != mode or record.get('bytes') != size or record.get('sha256') != digest:
            raise ValueError('wakeword receipt record differs from the canonical %s: %s'
                             % ('model pin' if canonical is None else 'source', name))
        path = root / name
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1:
            raise ValueError('wakeword file not a regular owner file: ' + name)
        if stat.S_IMODE(info.st_mode) != mode or info.st_mode & 0o022:
            raise ValueError('wakeword file mode differs: ' + name)
        data = path.read_bytes()
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('wakeword file differs from receipt: ' + name)
        if canonical is not None and data != canonical:
            raise ValueError('wakeword file differs from source: ' + name)
        parent = path.parent
        while parent != root:
            pinfo = os.lstat(parent)
            if not stat.S_ISDIR(pinfo.st_mode) or pinfo.st_uid != owner or pinfo.st_mode & 0o022:
                raise ValueError('wakeword directory unsafe: ' + str(parent.relative_to(root)))
            parent = parent.parent
    # Staged bytes equal canonical source, so the canonical policy is the staged policy.
    try:
        listening_policy()
    except PrepareError as exc:
        raise ValueError('wakeword %s' % exc) from None
    unit = (root / UNIT_PATH).read_text()
    if any(gate not in unit.splitlines() for gate in UNIT_GATES):
        raise ValueError('wakeword unit lost its config/marker gates')
    if require_privacy_dropin:
        # Staged by control (stage-control.py PRIVACY_DROPINS): the microphone master gate.
        dropin = root / PRIVACY_DROPIN
        if not dropin.is_file() or dropin.is_symlink() or \
                'ConditionPathExists=/' + MIC_GATE not in dropin.read_text().splitlines():
            raise ValueError('wakeword unit lacks the microphone privacy gate drop-in')
    links = _wants_links(root)
    if links:
        raise ValueError('wakeword unit enabled at boot: %s' % links)
    for name in FORBIDDEN + (MIC_GATE,):
        if os.path.lexists(root / name):
            raise ValueError('%s present: wakeword must ship off with the microphone denied' % name)
    return {'state': STATE, 'models_present': True, 'runtimes': runtimes, 'unit_enabled': False,
            'listening_requires_indicator': True, 'microphone_default': 'deny'}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--root', type=Path)
    p.add_argument('--receipt', type=Path)
    p.add_argument('--models-source', type=Path)
    p.add_argument('--runtime', action='append', choices=('onnx', 'tflite'))
    p.add_argument('--verify-models', action='store_true',
                   help='only hash-check --models-source against models.lock.json (no root, no writes)')
    args = p.parse_args()
    runtimes = tuple(args.runtime or ('onnx', 'tflite'))
    try:
        if args.verify_models:
            if args.models_source is None:
                p.error('--verify-models needs an explicit --models-source')
            listening_policy()
            print('wakeword models verified: %d files for %s' % (len(verify_models(args.models_source, runtimes)), ','.join(runtimes)))
            raise SystemExit(0)
        if args.root is None or args.receipt is None:
            p.error('--root and --receipt are required')
        receipt = install(args.root, args.models_source, runtimes)
    except (PrepareError, OSError) as exc:
        raise SystemExit('prepare-wakeword FAILED: %s' % exc)
    args.receipt.write_text(json.dumps(receipt, sort_keys=True, indent=2) + '\n')
