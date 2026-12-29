"""Root-side app store: the signed index, installs, grants, the app media registry and audit.

Runs only inside the root apps helper (apps-helper.py). Nothing here takes a path, URL or
command from the network: an app is named by its id, which must be in the signed index, and
media by its id inside a granted install.

Layout (/var/lib/lumenos/apps, root 0755; files root 0644 unless noted):
  state.json                   installs, grants, index floor
  index.json, index.json.sig   last accepted store index
  installed/<id>/<digest>/...  admitted package files, plus stream/<media>.h264
  media.json                   registry for lumenos-media (granted installs only)
  audit.jsonl                  0600; an action is refused when its audit line cannot be written
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import time
import urllib.request
from urllib.parse import urlsplit

def _shared(name, file):
    """Load a sibling module once under a fixed name so every importer shares its classes."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


P = _shared('lumenos_apps_package', 'apps_package.py')
PackageError, need = P.PackageError, P.need

ROOT = Path('/var/lib/lumenos/apps')
SIGNERS = Path('/usr/share/lumenos/apps/allowed_signers')
MEDIA_SOCKET = Path('/run/lumenos-media/control')
INDEX_URL = 'https://github.com/ril3y/lumenos/releases/download/app-index/'
REDIRECT_HOSTS = {'github.com', 'objects.githubusercontent.com', 'release-assets.githubusercontent.com'}
CARD_GRACE_S = 2


class _Redirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        need(url.scheme == 'https' and url.hostname in REDIRECT_HOSTS, 'store_redirect_refused')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit, timeout=30):
    """HTTPS GET with a byte cap; redirects only to GitHub's release hosts."""
    parsed = urlsplit(url)
    need(parsed.scheme == 'https' and parsed.hostname in REDIRECT_HOSTS, 'store_url_refused')
    opener = urllib.request.build_opener(_Redirects())
    request = urllib.request.Request(url, headers={'User-Agent': 'lumenos-apps/1', 'Accept': 'application/octet-stream'})
    try:
        with opener.open(request, timeout=timeout) as response:
            need(response.status == 200, 'store_unavailable')
            data = response.read(limit + 1)
    except PackageError:
        raise
    except (OSError, ValueError):
        raise PackageError('store_unavailable') from None
    need(len(data) <= limit, 'store_download_too_large')
    return data


def media_request(request, path=MEDIA_SOCKET):
    """One request to lumenos-media (root may connect)."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(5)
            conn.connect(str(path))
            conn.sendall((json.dumps(request) + '\n').encode())
            data = b''
            while not data.endswith(b'\n') and len(data) < 65536:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
        reply = json.loads(data)
    except (OSError, ValueError):
        raise PackageError('media_unavailable') from None
    need(type(reply) is dict, 'media_unavailable')
    return reply


def asset_id(app, media):
    return 'app_%s_%s' % (app, media)


class Store:
    def __init__(self, root=ROOT, signers=SIGNERS, fetcher=fetch, media=media_request,
                 clock=time.time, ssh_keygen=P.SSH_KEYGEN):
        self.root, self.signers = Path(root), Path(signers)
        self.fetch, self.media, self.clock, self.ssh_keygen = fetcher, media, clock, ssh_keygen

    # ------------------------------------------------------------ files
    def _write(self, path, data, mode=0o644):
        tmp = path.with_name('.' + path.name + '.tmp')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fchmod(fd, mode)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)

    def _json(self, path, value, mode=0o644):
        self._write(path, (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode(), mode)

    def _ensure(self):
        for path in (self.root, self.root / 'installed'):
            path.mkdir(mode=0o755, exist_ok=True)
            info = path.lstat()
            need(not os.path.islink(path) and info.st_uid == os.geteuid() and not info.st_mode & 0o022, 'apps_state_untrusted')

    def state(self):
        self._ensure()
        path = self.root / 'state.json'
        if not path.exists():
            return {'schema': 1, 'index': None, 'installs': {}}
        value = json.loads(path.read_text())
        need(type(value) is dict and value.get('schema') == 1, 'apps_state_invalid')
        return value

    def save(self, state):
        self._json(self.root / 'state.json', state)

    def audit(self, event, **fields):
        """Append one audit line or raise: callers refuse the action when this fails."""
        line = json.dumps({'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self.clock())), 'event': event, **fields},
                          sort_keys=True, separators=(',', ':')) + '\n'
        try:
            fd = os.open(self.root / 'audit.jsonl', os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            try:
                need(os.write(fd, line.encode()) == len(line.encode()), 'audit_unavailable')
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            raise PackageError('audit_unavailable') from None

    # ------------------------------------------------------------ index
    def index(self):
        path = self.root / 'index.json'
        return P.parse_index(path.read_bytes()) if path.exists() else None

    def refresh(self):
        state = self.state()
        raw = self.fetch(INDEX_URL + 'index.json', 1024 * 1024)
        sig = self.fetch(INDEX_URL + 'index.json.sig', 4096)
        keys = P.allowed_store_keys(self.signers)
        ok = False
        for principal, key in keys:
            try:
                ok = P.verify_signature(raw, sig, key, principal, 'lumenos-store', self.ssh_keygen)
                break
            except PackageError:
                continue
        need(ok, 'store_signature_invalid')
        idx = P.parse_index(raw)
        floor = state.get('index')
        if floor:
            need(idx['revision'] >= floor['revision'], 'store_index_rollback')
            need(idx['revision'] > floor['revision'] or P.sha256(raw) == floor['sha256'], 'store_index_conflict')
        self._write(self.root / 'index.json', raw)
        self._write(self.root / 'index.json.sig', sig)
        state['index'] = {'revision': idx['revision'], 'sha256': P.sha256(raw), 'checked': int(self.clock())}
        self.save(state)
        self.audit('store.refresh', revision=idx['revision'])
        return idx

    # ------------------------------------------------------------ installs
    def install(self, app_id):
        need(type(app_id) is str and P.APP_ID.fullmatch(app_id) is not None, 'app_id_invalid')
        state, idx = self.state(), self.index()
        need(idx is not None, 'store_not_checked')
        rows = [row for row in idx['apps'] if row['id'] == app_id]
        need(rows, 'app_not_in_store')
        row = rows[0]
        old = state['installs'].get(app_id)
        if old:
            need(row['revision'] >= old['revision'], 'app_revision_rollback')
            need(row['revision'] > old['revision'] or row['sha256'] == old['digest'], 'app_revision_conflict')
            if row['sha256'] == old['digest']:
                return old
        blob = self.fetch(row['url'], row['bytes'])
        pkg = P.admit(blob, idx['publishers'][row['publisher']], row['publisher'], expect=row, ssh_keygen=self.ssh_keygen)
        base = self.root / 'installed' / app_id
        base.mkdir(mode=0o755, exist_ok=True)
        final, tmp = base / pkg['digest'], base / ('.' + pkg['digest'] + '.tmp')
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(mode=0o755)
        for name, data in list(pkg['files'].items()) + [('stream/%s.h264' % m, item['stream']) for m, item in pkg['media'].items() if 'stream' in item]:
            path = tmp / name
            path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            self._write(path, data)
        if final.exists():
            shutil.rmtree(final)
        os.replace(tmp, final)
        if old:
            self._stop_if_playing(app_id)
            self._registry(state, drop=app_id)
        manifest = pkg['manifest']
        state['installs'][app_id] = {
            'id': app_id, 'digest': pkg['digest'], 'declaration': pkg['declaration'], 'revision': manifest['revision'],
            'version': manifest['version'], 'name': manifest['name'], 'description': manifest['description'],
            'publisher': manifest['publisher'], 'capabilities': manifest['capabilities'], 'limits': manifest['limits'],
            'panel': pkg['panel'], 'store_revision': idx['revision'],
            'media': {m: {k: v for k, v in item.items() if k != 'stream'} for m, item in pkg['media'].items()},
            'status': 'pending_consent', 'grant_revision': (old['grant_revision'] + 1) if old else 1, 'grant': None}
        self.save(state)
        for other in base.iterdir():
            if other.name != pkg['digest']:
                shutil.rmtree(other, ignore_errors=True)
        self.audit('app.install', app=app_id, digest=pkg['digest'], revision=manifest['revision'])
        return state['installs'][app_id]

    def _get(self, state, app_id):
        need(type(app_id) is str and app_id in state['installs'], 'app_not_installed')
        return state['installs'][app_id]

    def consent(self, app_id, grant_revision):
        state = self.state()
        app = self._get(state, app_id)
        need(app['status'] in ('pending_consent', 'revoked'), 'app_not_pending')
        need(type(grant_revision) is int and grant_revision == app['grant_revision'], 'app_grant_stale')
        self.audit('app.grant', app=app_id, digest=app['digest'], grant_revision=grant_revision, capabilities=app['capabilities'])
        app['status'] = 'granted'
        app['grant'] = {'store': 'lumenos', 'publisher': app['publisher']['id'], 'id': app_id, 'digest': app['digest'],
                        'grant_revision': grant_revision, 'capabilities': list(app['capabilities']), 'limits': dict(app['limits'])}
        self._registry(state)
        self.save(state)
        return app

    def revoke(self, app_id):
        state = self.state()
        app = self._get(state, app_id)
        self.audit('app.revoke', app=app_id, digest=app['digest'])
        self._stop_if_playing(app_id)
        app['status'], app['grant'] = 'revoked', None
        app['grant_revision'] += 1
        self._registry(state)
        self.save(state)
        return app

    def uninstall(self, app_id):
        state = self.state()
        self._get(state, app_id)
        self.audit('app.uninstall', app=app_id)
        self._stop_if_playing(app_id)
        del state['installs'][app_id]
        self._registry(state)
        self.save(state)
        shutil.rmtree(self.root / 'installed' / app_id, ignore_errors=True)
        return {'removed': True}

    def _registry(self, state, drop=None):
        """Rewrite media.json from granted installs only."""
        assets = {}
        for app_id, app in state['installs'].items():
            if app['status'] != 'granted' or app_id == drop or app['grant'] is None or app['grant']['digest'] != app['digest']:
                continue
            base = self.root / 'installed' / app_id / app['digest']
            for media_id, item in app['media'].items():
                if item['kind'] == 'audio':
                    assets[asset_id(app_id, media_id)] = {'audio': str(base / item['file'])}
                else:
                    assets[asset_id(app_id, media_id)] = {'gc520': str(base / 'stream' / (media_id + '.h264')), 'fallback': str(base / item['file'])}
        self._json(self.root / 'media.json', {'schema': 1, 'assets': assets})

    # ------------------------------------------------------------ actions
    def _playing_app(self):
        reply = self.media({'op': 'status'})
        current = reply.get('asset') if reply.get('ok') else None
        if type(current) is str and current.startswith('app_') and current.count('_') == 2:
            return current.split('_')[1], current.split('_')[2]
        return None

    def _stop_if_playing(self, app_id):
        playing = self._playing_app()
        if playing and playing[0] == app_id:
            reply = self.media({'op': 'stop', 'request_id': 'apps-stop-%d' % time.time_ns()})
            need(reply.get('ok'), 'media_stop_failed')

    def check(self, app_id, verb, args):
        """Authorize one platform verb without side effects; returns what the card needs."""
        state = self.state()
        app = self._get(state, app_id)
        grant = app['grant']
        need(app['status'] == 'granted' and grant is not None and grant['digest'] == app['digest']
             and grant['grant_revision'] == app['grant_revision'], 'app_not_granted')
        need(verb in ('media.play', 'media.stop'), 'app_verb_unknown')
        need(type(args) is dict, 'app_args_invalid')
        if verb == 'media.stop':
            need(args == {}, 'app_args_invalid')
            return {'app': app_id, 'verb': verb}
        need(set(args) == {'media', 'surface'} and type(args['media']) is str, 'app_args_invalid')
        need('media:play' in grant['capabilities'], 'app_capability_missing')
        item = app['media'].get(args['media'])
        need(item is not None, 'app_media_unknown')
        surface = 'audio' if item['kind'] == 'audio' else 'stage'
        need(args['surface'] == surface, 'app_surface_invalid')
        need(surface == 'audio' and 'display:card' in grant['capabilities'] or surface == 'stage' and 'display:stage' in grant['capabilities'], 'app_capability_missing')
        return {'app': app_id, 'verb': verb, 'media': args['media'], 'surface': surface, 'title': item['title'],
                'app_name': app['name'], 'seconds': item['seconds'], 'ttl_s': int(item['seconds'] + CARD_GRACE_S + 0.999)}

    def act(self, app_id, verb, args, request_id):
        ok = self.check(app_id, verb, args)
        self.audit('app.action', app=app_id, verb=verb, media=ok.get('media'))
        if verb == 'media.stop':
            self._stop_if_playing(app_id)
            return ok
        reply = self.media({'op': 'start', 'request_id': request_id, 'asset_id': asset_id(app_id, ok['media'])})
        if not reply.get('ok'):
            error = str(reply.get('error', ''))
            raise PackageError('media_busy' if 'owns the output' in error else 'media_unavailable')
        return ok

    # ------------------------------------------------------------ status
    def status(self):
        state, idx = self.state(), None
        try:
            idx = self.index()
        except PackageError:
            idx = None
        try:
            playing = self._playing_app()
        except PackageError:
            playing = None
        installs = []
        for app_id, app in sorted(state['installs'].items()):
            row = {k: app[k] for k in ('id', 'version', 'name', 'description', 'publisher', 'status', 'capabilities', 'limits', 'panel', 'grant_revision')}
            row['media'] = [{'id': m, 'title': i['title'], 'kind': i['kind'], 'seconds': round(i['seconds'], 2), 'poster': 'poster' in i}
                            for m, i in app['media'].items()]
            row['playing'] = None
            if playing and playing[0] == app_id and playing[1] in app['media']:
                item = app['media'][playing[1]]
                row['playing'] = {'media': playing[1], 'surface': 'audio' if item['kind'] == 'audio' else 'stage', 'title': item['title']}
            installs.append(row)
        store = {'revision': idx['revision'] if idx else None, 'checked': (state.get('index') or {}).get('checked'),
                 'apps': [{k: r[k] for k in ('id', 'title', 'summary', 'version', 'publisher', 'capabilities', 'limits')} |
                          {'installed': r['id'] in state['installs']} for r in (idx['apps'] if idx else [])]}
        return {'installs': installs, 'store': store}

    def media_file(self, app_id, media_id, part):
        """(content_type, absolute path) of a granted install's clip or poster for the owner."""
        state = self.state()
        app = self._get(state, app_id)
        need(app['status'] == 'granted', 'app_not_granted')
        item = app['media'].get(media_id)
        need(item is not None and part in ('clip', 'poster'), 'app_media_unknown')
        if part == 'poster':
            need('poster' in item, 'app_media_unknown')
            name, kind = item['poster'], item['poster_type']
        else:
            name, kind = item['file'], 'audio/wav' if item['kind'] == 'audio' else 'video/mp4'
        return kind, self.root / 'installed' / app_id / app['digest'] / name
