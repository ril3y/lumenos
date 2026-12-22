#!/usr/bin/env python3
"""Install the pinned LumenOS web UI release into a staged image root.

The UI is its own repo (github.com/ril3y/lumenos-ui) and ships as a release:
a manifest (per-file sha256) and a tar.gz archive. build/locks/lumenos-ui.json
pins both by URL, size and sha256. This step verifies them and installs the
release at /opt/lumenos/ui/<version>, with an atomic `current` link. It uses the
on-device updater's own staging code (services/lumenos-update), so a release is
verified the same way at image build and on the Mirror. The updater later
replaces `current` with newer signed releases; this image-installed version is
the factory fallback.

Nothing from the release is executed here. Hardware rendering is not implied.
"""
import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[1]
UPDATER = REPO / 'services/lumenos-update/lumenos-update'
PLATFORM = REPO / 'services/lumenos-update/platform.json'
UI_DIR = 'opt/lumenos/ui'
VERSION_RE = re.compile(r'^[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.]+)?$')
HEX64 = re.compile(r'^[0-9a-f]{64}$')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_updater():
    loader = importlib.machinery.SourceFileLoader('lumenos_update_for_image', str(UPDATER))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def check_lock(lock, platform=None):
    platform = platform if platform is not None else json.loads(PLATFORM.read_text())
    if not isinstance(lock, dict) or lock.get('schema') != 2 or lock.get('project') != 'lumenos-ui' \
            or lock.get('component') != 'ui' or lock.get('status') != 'pinned':
        raise ValueError('UI lock must be schema 2, project lumenos-ui, component ui, status pinned')
    release = lock.get('release')
    if not isinstance(release, dict):
        raise ValueError('UI lock has no release')
    version = release.get('version')
    if not isinstance(version, str) or not VERSION_RE.match(version) or release.get('tag') != 'v' + version:
        raise ValueError('UI lock version/tag invalid')
    if not isinstance(release.get('source_commit'), str) or not re.fullmatch(r'[0-9a-f]{40}', release['source_commit']):
        raise ValueError('UI lock needs the 40-hex source commit')
    if type(release.get('platform_api')) is not int or release.get('platform_api') not in platform.get('ui_api', []):
        raise ValueError('UI release platform_api %r is not supported by this image %r'
                         % (release.get('platform_api'), platform.get('ui_api')))
    for key in ('manifest', 'archive'):
        ref = release.get(key)
        if not isinstance(ref, dict) or not HEX64.match(str(ref.get('sha256', ''))) \
                or type(ref.get('bytes')) is not int or ref['bytes'] <= 0:
            raise ValueError('UI lock %s reference malformed' % key)
        url = urlsplit(ref.get('url', ''))
        if url.scheme != 'https' or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError('UI lock %s needs a credential-free https URL' % key)
    return release


def make_fetcher(release, cache=None, network=None):
    """Serve the two pinned URLs from a local cache dir (by file name) or the network."""
    allowed = {release['manifest']['url']: release['manifest'], release['archive']['url']: release['archive']}

    def fetch(url, limit):
        ref = allowed.get(url)
        if ref is None:
            raise ValueError('UI fetch outside the lock: ' + url)
        if cache is not None:
            path = Path(cache) / url.rsplit('/', 1)[1]
            data = path.read_bytes()
        else:
            data = network(url, min(limit, ref['bytes']))
        if len(data) != ref['bytes'] or sha(data) != ref['sha256']:
            raise ValueError('UI artifact does not match the lock: ' + url)
        return data
    return fetch


def load_policy(name):
    spec = importlib.util.spec_from_file_location('ui_' + name.replace('-', '_') + '_policy', Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def require_platform(root, api):
    """API 1 needs only the web kiosk. API 2 needs the validated control component
    (owner/agent API, /display feed). API 3 additionally needs face delivery: a control
    component that serves GET /face + face_tag and a web component whose lumenos-web
    proxies /api/face. API4 additionally requires both negotiated face schemas and the
    full validated web payload. All checks precede UI image mutation."""
    if api < 2:
        return
    control = load_policy('prepare-control').validate(root, owner=os.getuid())
    if api not in control.get('serves_ui_api', []):
        raise ValueError('control component does not serve UI platform_api %r' % api)
    if api >= 3:
        web = load_policy('prepare-web-kiosk')
        try:
            receipt = json.loads((root / web.RECEIPT).read_text())
        except (OSError, ValueError) as error:
            raise ValueError('UI platform_api %r needs the web component receipt' % api) from error
        web.validate_receipt(receipt)
        if api not in receipt.get('serves_ui_api', []):
            raise ValueError('web component does not serve UI platform_api %r' % api)
        served = root / 'usr/local/sbin/lumenos-web'
        if served.is_symlink() or not served.is_file() or sha(served.read_bytes()) != receipt['files']['usr/local/sbin/lumenos-web']['sha256']:
            raise ValueError('installed lumenos-web differs from the web component receipt')
        if api>=4:
            if control.get('face_schemas')!=[1,2]or receipt.get('face_schemas')!=[1,2]:
                raise ValueError('UI platform_api 4 needs negotiated face schemas [1, 2]')
            web.validate(root,receipt,owner=os.getuid())


def prepare(lock_bytes, root, cache=None, updater=None):
    root = Path(root).resolve(strict=True)
    if root == Path('/') or not root.is_dir():
        raise ValueError('UI destination must be a staged image root, never /')
    lock = json.loads(lock_bytes)
    # The staged image's own declaration (shipped by the web component) is what the
    # device updater will enforce later; admit against it when it is already there.
    declared = root / 'usr/share/lumenos/update/platform.json'
    release = check_lock(lock, json.loads(declared.read_text()) if declared.is_file() and not declared.is_symlink() else None)
    require_platform(root, release['platform_api'])
    updater = updater or load_updater()
    base = root / UI_DIR
    if os.path.lexists(base / 'current') or os.path.lexists(base / release['version']):
        raise ValueError('refusing to overwrite an existing UI install')
    for part in ('opt', 'opt/lumenos', UI_DIR):
        path = root / part
        if path.is_symlink():
            raise ValueError('UI install path has a symlink: ' + part)
        path.mkdir(mode=0o755, exist_ok=True)
        path.chmod(0o755)
    updater.OPT = root / 'opt/lumenos'
    channel = {'version': release['version'], 'platform_api': release['platform_api'],
               'manifest': release['manifest'], 'archive': release['archive']}
    fetch = make_fetcher(release, cache, network=updater.fetch)
    try:
        final = updater.stage_release('ui', channel, fetcher=fetch)
        updater.switch_current('ui', release['version'])
    except updater.UpdateError as error:
        raise ValueError(str(error))
    for path in [final, *final.rglob('*')]:
        path.chmod(0o755 if path.is_dir() else 0o644)
    manifest_bytes = (final / 'manifest.json').read_bytes()
    return {'schema': 2, 'project': 'lumenos-ui', 'state': 'installed',
            'version': release['version'], 'tag': release['tag'],
            'source_commit': release['source_commit'], 'platform_api': release['platform_api'],
            'path': UI_DIR + '/' + release['version'], 'current': UI_DIR + '/current',
            'manifest_sha256': sha(manifest_bytes), 'archive_sha256': release['archive']['sha256'],
            'lock_sha256': sha(lock_bytes), 'hardware_qualified': False,
            'runtime_rendering': 'not tested by image build'}


def validate(root, receipt, owner=0):
    """Re-check an installed image: link, manifest identity, every file, ownership/modes."""
    root = Path(root).resolve(strict=True)
    if receipt.get('schema') != 2 or receipt.get('state') != 'installed' or receipt.get('hardware_qualified') is not False:
        raise ValueError('UI receipt identity/state invalid')
    version = receipt.get('version', '')
    if not VERSION_RE.match(version) or receipt.get('path') != UI_DIR + '/' + version:
        raise ValueError('UI receipt version/path invalid')
    link = root / UI_DIR / 'current'
    if not link.is_symlink() or os.readlink(link) != version:
        raise ValueError('UI current link does not select the receipt version')
    release = root / receipt['path']
    manifest_bytes = (release / 'manifest.json').read_bytes()
    if sha(manifest_bytes) != receipt.get('manifest_sha256'):
        raise ValueError('installed UI manifest differs from receipt')
    manifest = json.loads(manifest_bytes)
    if manifest.get('version') != version or manifest.get('component') != 'ui':
        raise ValueError('installed UI manifest identity differs')
    expected = {entry['path'] for entry in manifest['files']} | {'manifest.json'}
    actual = {p.relative_to(release).as_posix() for p in release.rglob('*') if not p.is_dir()}
    if actual != expected:
        raise ValueError('installed UI file set differs from its manifest')
    for entry in manifest['files']:
        path = release / entry['path']
        data = path.read_bytes()
        if len(data) != entry['bytes'] or sha(data) != entry['sha256']:
            raise ValueError('installed UI file differs: ' + entry['path'])
    for path in [release, *release.rglob('*'), root / UI_DIR, root / 'opt/lumenos']:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
            raise ValueError('UI payload must be trusted and non-writable: ' + str(path.relative_to(root)))
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--lock', type=Path, required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--cache', type=Path, help='offline dir holding the pinned manifest/archive by file name')
    args = parser.parse_args(argv)
    receipt = prepare(args.lock.read_bytes(), args.root, args.cache)
    args.receipt.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    print('UI %s installed at /%s (current); rendering not implied' % (receipt['version'], receipt['path']))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit('UI preparation REFUSED: ' + str(error))
