#!/usr/bin/env python3
"""Package the actual source-controlled web kiosk; no services/target code run."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import stat

REPO = Path(__file__).resolve().parents[1]
WEB = 'usr/share/lumenos/www/'
UI_WWW = '/opt/lumenos/ui/current/www'
RECEIPT = 'usr/share/lumenos/web-component.json'
# UI platform APIs this lumenos-web serves: 1 kiosk/static, 2 /api/display + dismiss
# proxies, 3 the /api/face proxy, 4 negotiated face schemas 1/2 on poll + document.
SERVES_UI_API = [1, 2, 3, 4]
ACTIVATION_UNITS = ('lumenos-web.socket', 'lumenos-page-accounts.service')
UNITS = ('lumenos-web', 'lumenos-kiosk', 'lumenos-ui-state',
         'lumenos-conditions', 'lumenos-brief')
WEB_ELFS = (
    'usr/bin/cog', 'usr/bin/bwrap', 'usr/bin/setpriv', 'usr/bin/wayland-info',
    'usr/lib/aarch64-linux-gnu/cog/modules/libcogplatform-wl.so',
    'usr/lib/aarch64-linux-gnu/libWPEWebKit-2.0.so.1',
    'usr/lib/aarch64-linux-gnu/wpe-webkit-2.0/WPEWebProcess',
)


def face_schemas(path):
    """Read the explicit source capability without importing/starting target code.
    The declaration is bound into the receipt; delivery behavior is replayed in tests.
    Missing, computed, duplicate, boolean or partial declarations fail closed.
    """
    try:
        tree=ast.parse(Path(path).read_bytes())
        declarations=[]
        for node in tree.body:
            targets=node.targets if isinstance(node,ast.Assign)else [node.target]if isinstance(node,ast.AnnAssign)else []
            if any(isinstance(target,ast.Name)and target.id=='FACE_SCHEMAS'for target in targets):
                declarations.append(ast.literal_eval(node.value))
        if len(declarations)!=1:raise ValueError('missing/duplicate capability')
        value=declarations[0]
        if not isinstance(value,(list,tuple))or list(value)!=[1,2]or any(type(n)is not int for n in value):raise ValueError('unsupported capability')
        return list(value)
    except (OSError,ValueError,TypeError,SyntaxError)as error:
        raise ValueError('web component source needs face schemas [1, 2]')from error


def source_map(repo=REPO):
    files = {}
    # The UI itself (www/ assets and lib/ feeders) is NOT copied from this source
    # tree: it comes from the pinned, verified lumenos-ui release installed by
    # image/prepare-ui-release.py at /opt/lumenos/ui/<version> (+ `current`).
    # This component packages the image-side services, server and updater.
    for name in ('lumenos-kiosk-launch', 'lumenos-web'):
        files['usr/local/sbin/' + name] = ('services/lumenos-kiosk/' + name, 0o755)
    for unit in UNITS:
        files['etc/systemd/system/' + unit + '.service'] = (
            'services/lumenos-kiosk/' + unit + '.service', 0o644)
    for unit in ACTIVATION_UNITS:
        files['etc/systemd/system/' + unit] = ('services/lumenos-kiosk/' + unit, 0o644)
    files['usr/lib/sysusers.d/lumenos-web.conf'] = ('services/lumenos-kiosk/lumenos-web.conf', 0o644)
    files['etc/lumenos/kiosk.conf'] = ('services/lumenos-kiosk/kiosk.conf', 0o644)
    # On-device updater (signed UI releases; see docs/lumenos-updates.md).
    files['usr/local/sbin/lumenos-update'] = ('services/lumenos-update/lumenos-update', 0o755)
    for name in ('developer_policy', 'developer_store', 'developer_transport', 'developer_runtime', 'developer_settings', 'os_delta'):
        files['usr/local/lib/lumenos-update/' + name + '.py'] = ('services/lumenos-update/' + name + '.py', 0o644)
    for name in ('lumenos-update.service', 'lumenos-update.timer', 'lumenos-update-recover.service'):
        files['etc/systemd/system/' + name] = ('services/lumenos-update/' + name, 0o644)
    files['etc/lumenos/update.conf'] = ('services/lumenos-update/update.conf', 0o644)
    files['usr/share/lumenos/update/update-dispatch'] = ('services/lumenos-update/update-dispatch', 0o644)
    files['usr/lib/systemd/system/lumenos-update-policy.service'] = ('services/lumenos-update/lumenos-update-policy.service', 0o644)
    # These requirements belong to the current root image only. The ExecStart guard
    # copied into /etc survives rollback without requiring a missing old-slot unit.
    for unit in ('lumenos-update', 'lumenos-os-update', 'lumenos-boot-ok'):
        files['usr/lib/systemd/system/' + unit + '.service.d/10-owner-update-policy.conf'] = ('services/lumenos-update/10-owner-update-policy.conf', 0o644)
    for name in ('platform.json', 'allowed_signers'):
        files['usr/share/lumenos/update/' + name] = ('services/lumenos-update/' + name, 0o644)
    # Media manager: GC520 first, Hantro fallback; plays registered assets only.
    files['usr/local/sbin/lumenos-media'] = ('services/lumenos-media/lumenos-media', 0o755)
    files['usr/local/lib/lumenos-media/stage_run.py'] = ('services/lumenos-media/stage_run.py', 0o644)
    files['etc/systemd/system/lumenos-media.service'] = ('services/lumenos-media/lumenos-media.service', 0o644)
    files['etc/systemd/system/lumenos-media-localstop.socket'] = ('services/lumenos-media/lumenos-media-localstop.socket', 0o644)
    files['etc/lumenos/media/assets.json'] = ('services/lumenos-media/assets.json', 0o644)
    # Demo media named by assets.json (scripts/media/make-demo-assets.py): LumenOS's CC0 video
    # and the CC-BY-3.0 freedesktop "complete" chime, shipped with its attribution and license.
    for name in ('demo-video.h264', 'demo-video.mp4', 'chime.wav', 'manifest.json', 'CREDITS.txt'):
        files['usr/share/lumenos/media/' + name] = ('services/lumenos-media/assets/' + name, 0o644)
    files['usr/share/lumenos/media/CC-BY-3.0.txt'] = (
        'licenses/sound-theme-freedesktop-0.8/CC-BY-3.0.txt', 0o644)
    files['opt/lumenos/diagnostics/diagnose-presence.py'] = (
        'scripts/camera/diagnose-presence.py', 0o755)
    # Include existing source-of-truth display/camera/runtime contracts in receipt.
    for name in ('etc/xdg/weston/weston.ini', 'etc/tmpfiles.d/lumenos-sensors.conf',
                 'etc/systemd/system/camhub.service', 'usr/local/sbin/camhub.sh',
                 'usr/local/sbin/camset.sh', 'etc/modprobe.d/mirror-camera.conf'):
        files[name] = ('rootfs/overlay/' + name, 0o755 if name.endswith('.sh') else 0o644)
    return files


def safe_destination(root, name):
    path = root / name
    parent = root
    for part in Path(name).parts[:-1]:
        parent /= part
        if parent.is_symlink():
            raise ValueError('web destination has symlink parent: ' + name)
        parent.mkdir(exist_ok=True, mode=0o755)
        parent.chmod(0o755)
    if path.is_symlink():
        raise ValueError('web destination is a symlink: ' + name)
    return path


def install(root, repo=REPO):
    root = Path(root).resolve(strict=True)
    if root == Path('/'):
        raise ValueError('staged image root required')
    if (root / RECEIPT).exists():
        raise ValueError('refuse overwrite of prepared web component')
    face_capabilities=face_schemas(repo/'services/lumenos-kiosk/lumenos-web')
    records = {}
    # Validate all source bytes before first destination write.
    payloads = []
    for name, (source, mode) in source_map(repo).items():
        path = repo / source
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 4 * 1024**2:
            raise ValueError('invalid web source: ' + source)
        data = path.read_bytes()
        payloads.append((name, source, mode, data))
    for name, source, mode, data in payloads:
        target = safe_destination(root, name)
        target.write_bytes(data); target.chmod(mode)
        records[name] = {'source': source, 'bytes': len(data), 'mode': mode,
                         'sha256': hashlib.sha256(data).hexdigest()}
    # A stop listener belongs to the running manager, not sockets.target. Remove
    # the earlier engineering image's independent activation link on derivation.
    old_stop = root / 'etc/systemd/system/sockets.target.wants/lumenos-media-localstop.socket'
    if os.path.lexists(old_stop):
        if not old_stop.is_symlink() or os.readlink(old_stop) not in (
                '/etc/systemd/system/lumenos-media-localstop.socket', '../lumenos-media-localstop.socket'):
            raise ValueError('unexpected standalone local-stop activation entry')
        old_stop.unlink()
    # This is a generic profile default; firstboot may select another timezone.
    # Do not export TZ in a launcher and override the user's later choice.
    zone = root / 'usr/share/zoneinfo/America/New_York'
    if not zone.is_file():
        raise ValueError('tzdata America/New_York missing from staged root')
    localtime = root / 'etc/localtime'
    if localtime.exists() or localtime.is_symlink():
        localtime.unlink()
    localtime.symlink_to('/usr/share/zoneinfo/America/New_York')
    (root / 'etc/timezone').write_text('America/New_York\n')
    (root / 'etc/timezone').chmod(0o644)
    # No dynamic JSON/symlinks inside the static assets; HTTP exposes three exact
    # /run scalar paths instead. An operator compatibility path remains read-only.
    home = root / 'home/mirror'
    if not home.is_dir() or home.is_symlink():
        raise ValueError('mirror home must be created before web preparation')
    compat = home / 'lumenos'
    if os.path.lexists(compat):
        raise ValueError('refuse overwrite of operator home payload')
    compat.symlink_to(UI_WWW)
    receipt = {'schema': 1, 'id': 'lumenos-web-kiosk', 'state': 'installed',
               'source_tree_sha256': hashlib.sha256(json.dumps(records, sort_keys=True,
                   separators=(',', ':')).encode()).hexdigest(),
               'files': records, 'units': list(UNITS), 'activation_units': list(ACTIVATION_UNITS), 'serves_ui_api': SERVES_UI_API, 'face_schemas':face_capabilities,
               'url': 'http://127.0.0.1:8080/ui/lumenos-ui/?kiosk=1&input=native',
               'default_timezone': 'America/New_York',
               'symlinks': {'etc/localtime': '/usr/share/zoneinfo/America/New_York',
                            'home/mirror/lumenos': UI_WWW},
               'camera_activation': 'none; native presence and dim require absent prototype markers',
               'hardware_qualified': False,
               'scope': 'source packaging only; Cog service and fresh image need target qualification'}
    safe_destination(root, RECEIPT).write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    (root / RECEIPT).chmod(0o644)
    return receipt


def validate_receipt(receipt):
    names = set(source_map())
    if (receipt.get('schema'), receipt.get('id'), receipt.get('state')) != (1, 'lumenos-web-kiosk', 'installed'):
        raise ValueError('invalid web component identity/state')
    if (set(receipt.get('files', {})) != names or receipt.get('units') != list(UNITS)
            or receipt.get('activation_units') != list(ACTIVATION_UNITS)):
        raise ValueError('web component missing required source files/units')
    if receipt.get('hardware_qualified') is not False:
        raise ValueError('source packaging cannot claim target qualification')
    if receipt.get('face_schemas')!=[1,2]or any(type(n)is not int for n in receipt.get('face_schemas',[])):
        raise ValueError('web component face schemas differ')
    if receipt.get('serves_ui_api') != SERVES_UI_API:
        raise ValueError('web component UI API declaration differs')
    expected_links = {'etc/localtime': '/usr/share/zoneinfo/America/New_York',
                      'home/mirror/lumenos': UI_WWW}
    if receipt.get('symlinks') != expected_links or receipt.get('default_timezone') != 'America/New_York':
        raise ValueError('web profile links/timezone differ')
    if receipt.get('url') != 'http://127.0.0.1:8080/ui/lumenos-ui/?kiosk=1&input=native':
        raise ValueError('web profile URL/native input differs')
    for name, (source, mode) in source_map().items():
        item = receipt['files'][name]
        if item.get('source') != source or item.get('mode') != mode or not isinstance(item.get('bytes'), int) or not 0 < item['bytes'] <= 4 * 1024**2 or not isinstance(item.get('sha256'), str) or len(item['sha256']) != 64 or any(c not in '0123456789abcdef' for c in item['sha256']):
            raise ValueError('invalid web source record: ' + name)
    fingerprint = hashlib.sha256(json.dumps(receipt['files'], sort_keys=True,
        separators=(',', ':')).encode()).hexdigest()
    if receipt.get('source_tree_sha256') != fingerprint:
        raise ValueError('web source fingerprint mismatch')


def validate_packages(receipt):
    required = {line.strip() for line in (REPO / 'image/required-web-packages.txt').read_text().splitlines()
                if line.strip() and not line.startswith('#')}
    records = receipt.get('packages', [])
    if receipt.get('target_architecture') != 'arm64' or len(records) != len(required) or {p.get('package') for p in records} != required:
        raise ValueError('web runtime package receipt lacks mandatory packages')
    if any(p.get('architecture') not in ('arm64', 'all') or not isinstance(p.get('version'), str) or not p['version'] for p in records):
        raise ValueError('web runtime package version/architecture missing')


def validate(root, receipt, owner=0):
    root = Path(root).resolve(strict=True)
    validate_receipt(receipt)
    if json.loads((root / RECEIPT).read_text()) != receipt:
        raise ValueError('web installed/build receipt mismatch')
    for name, record in receipt['files'].items():
        path = root / name
        parent = path
        while parent != root:
            info = parent.lstat()
            if stat.S_ISLNK(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
                raise ValueError('web payload must be trusted/non-writable: ' + name)
            parent = parent.parent
        if not path.is_file() or path.stat().st_size != record['bytes'] or hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256'] or stat.S_IMODE(path.stat().st_mode) != record['mode']:
            raise ValueError('web payload mismatch: ' + name)
    face_schemas(root/'usr/local/sbin/lumenos-web')
    for name, target in receipt['symlinks'].items():
        path = root / name
        if not path.is_symlink() or os.readlink(path) != target:
            raise ValueError('web profile link mismatch: ' + name)
    if (root / 'etc/timezone').read_text() != 'America/New_York\n':
        raise ValueError('web profile default timezone differs')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    args = parser.parse_args()
    try:
        args.receipt.write_text(json.dumps(install(args.root), sort_keys=True, indent=2) + '\n')
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit('web image preparation refused: ' + str(error))
