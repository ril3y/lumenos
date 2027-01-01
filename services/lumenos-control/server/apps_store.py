"""Root-side app store: the signed index, installs, grants, the app media registry and audit.

Runs only inside the root apps helper (apps-helper.py). Nothing here takes a path, URL or
command from the network: an app is named by its id, which must be in the signed index, and
media by its id inside a granted install.

Layout (/var/lib/lumenos/apps, root 0755; files root 0644 unless noted):
  state.json                   installs, grants, index floor
  index.json, index.json.sig   last accepted store index
  installed/<id>/<digest>/...  admitted package files, plus stream/<media>.h264|.wav|.argb (derived)
  media.json                   registry for lumenos-media (granted installs only)
  audit.jsonl                  0600; an action is refused when its audit line cannot be written
"""
import hashlib
import importlib.util
import fcntl
import json
import os
import re
import secrets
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
STREAM_EXT = {'audio': 'wav', 'video': 'h264', 'overlay': 'argb'}
PackageError, need = P.PackageError, P.need

ROOT = Path('/var/lib/lumenos/apps')
SIGNERS = Path('/usr/share/lumenos/apps/allowed_signers')
MEDIA_SOCKET = Path('/run/lumenos-media/control')
INDEX_URL = 'https://github.com/ril3y/lumenos/releases/download/app-index/'
REDIRECT_HOSTS = {'github.com', 'objects.githubusercontent.com', 'release-assets.githubusercontent.com'}
CARD_GRACE_S = 2
ACTIONS = Path('/run/lumenos-apps/actions')
PREPARE_TTL_S = 10
RETIRE_WAIT_S = 15   # lumenos-media: SIGTERM, SIGKILL after 10 s, then reap
LEASE_S = 3          # visibility lease lumenos-media enforces; the web renews it while the card is seen
ACTIONS_MAX = 32     # live prepared actions at once
STATE_MAX = 1024 * 1024
AUDIT_MAX = 1024 * 1024
INSTALLED_MAX = 512 * 1024 * 1024   # every installed app together
FREE_RESERVE = 256 * 1024 * 1024    # never fill the data partition
BOOT_ID = Path('/proc/sys/kernel/random/boot_id')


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


class _Lock:
    def __init__(self, fd):
        self.fd = fd

    def __enter__(self):
        return self

    def __exit__(self, *_):
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)


class Store:
    def __init__(self, root=ROOT, signers=SIGNERS, fetcher=fetch, media=media_request,
                 clock=time.time, ssh_keygen=P.SSH_KEYGEN, actions=ACTIONS, monotonic=time.monotonic,
                 sleep=time.sleep, boot_id=lambda: BOOT_ID.read_text().strip(), admission=None):
        self.root, self.signers, self.actions = Path(root), Path(signers), Path(actions)
        self.fetch, self.media, self.clock, self.ssh_keygen = fetcher, media, clock, ssh_keygen
        self.monotonic, self.sleep, self.boot_id = monotonic, sleep, boot_id
        # Untrusted video/overlay parsing happens in the sandboxed worker (lumenos-apps-admission), never here.
        self.admission = admission or P.A.SocketAdmission()

    def locked(self, exclusive):
        """One flock across every helper process (socket Accept=yes runs one per request)."""
        self._ensure()
        fd = os.open(self.root / '.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        return _Lock(fd)

    # ------------------------------------------------------------ files
    def _write(self, path, data, mode=0o644):
        tmp = path.with_name('.%s.%s.tmp' % (path.name, secrets.token_hex(6)))
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fchmod(fd, mode)
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            tmp.unlink(missing_ok=True)
            raise
        os.close(fd)
        os.replace(tmp, path)
        self._fsync_dir(path.parent)

    @staticmethod
    def _fsync_dir(path):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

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
        try:
            with open(path, 'rb') as f:
                raw = f.read(STATE_MAX + 1)
            need(len(raw) <= STATE_MAX, 'apps_state_invalid')
            value = json.loads(raw)
        except ValueError:
            raise PackageError('apps_state_invalid') from None
        need(type(value) is dict and value.get('schema') == 1 and type(value.get('installs')) is dict
             and (value.get('index') is None or type(value['index']) is dict)
             and type(value.get('grant_counter', 0)) is int, 'apps_state_invalid')
        return value

    def save(self, state):
        raw = (json.dumps(state, sort_keys=True, separators=(',', ':')) + '\n').encode()
        need(len(raw) <= STATE_MAX, 'apps_state_too_large')
        self._write(self.root / 'state.json', raw)

    def audit(self, event, **fields):
        """Append one audit line or raise: callers refuse the action when this fails."""
        line = json.dumps({'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self.clock())), 'event': event, **fields},
                          sort_keys=True, separators=(',', ':')) + '\n'
        try:
            log = self.root / 'audit.jsonl'
            if log.exists() and not log.is_symlink() and log.is_file() and log.stat().st_size > AUDIT_MAX:
                os.replace(log, self.root / 'audit.1.jsonl')  # keep one previous generation
            fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            try:
                need(os.write(fd, line.encode()) == len(line.encode()), 'audit_unavailable')
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            raise PackageError('audit_unavailable') from None

    # ------------------------------------------------------------ index
    def index(self, state=None):
        """The cached index, only if it is exactly the one the saved floor names: a crash
        between writing the cache and the floor reads as 'not checked', never as a mix."""
        floor = (state or self.state()).get('index')
        path = self.root / 'index.json'
        if not floor or not path.exists():
            return None
        with open(path, 'rb') as f:
            raw = f.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024 or P.sha256(raw) != floor['sha256']:
            return None
        return P.parse_index(raw)

    def refresh(self):
        return self.refresh_commit(self.refresh_fetch())

    def refresh_fetch(self):
        """Network and signature work, outside the state lock."""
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
        P.parse_index(raw)
        return raw, sig

    def refresh_commit(self, fetched):
        """Floor check and publication, under the state lock (re-reads the current floor)."""
        raw, sig = fetched
        state = self.state()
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
        fetched = self.install_fetch(app_id)
        return fetched if 'id' in fetched else self.install_commit(app_id, fetched)

    def _install_row(self, app_id, state):
        need(type(app_id) is str and P.APP_ID.fullmatch(app_id) is not None, 'app_id_invalid')
        idx = self.index(state)
        need(idx is not None, 'store_not_checked')
        rows = [row for row in idx['apps'] if row['id'] == app_id]
        need(rows, 'app_not_in_store')
        row = rows[0]
        old = state['installs'].get(app_id)
        if old:
            need(row['publisher'] == old['publisher']['id'], 'app_publisher_changed')
            need(row['revision'] >= old['revision'], 'app_revision_rollback')
            need(row['revision'] > old['revision'] or row['sha256'] == old['digest'], 'app_revision_conflict')
        return idx, row, old

    def install_fetch(self, app_id):
        """Download and admit outside the state lock. Returns the existing install when it is
        already this package, else the admitted package for install_commit."""
        state = self.state()
        idx, row, old = self._install_row(app_id, state)
        if old and row['sha256'] == old['digest']:
            return old
        self._check_space(row)
        blob = self.fetch(row['url'], row['bytes'])
        pkg = P.admit(blob, idx['publishers'][row['publisher']], row['publisher'], expect=row, ssh_keygen=self.ssh_keygen,
                      admission=self.admission)
        return {'row': row, 'store_revision': idx['revision'], 'pkg': pkg}

    def install_commit(self, app_id, fetched):
        """Publish under the state lock: the index row must still be the one admitted."""
        state = self.state()
        idx, row, old = self._install_row(app_id, state)
        need(row == fetched['row'] and idx['revision'] == fetched['store_revision'], 'store_changed_retry')
        if old and row['sha256'] == old['digest']:
            return old
        pkg = fetched['pkg']
        # The real budget, under the lock: the exact bytes this install will write (package
        # files plus every derived stream), not an estimate from the archive size.
        self._check_space(row, exact=sum(len(d) for d in pkg['files'].values())
                          + sum(len(i['stream']) for i in pkg['media'].values()))
        base = self.root / 'installed' / app_id
        base.mkdir(mode=0o755, exist_ok=True)
        final, tmp = base / pkg['digest'], base / ('.' + pkg['digest'] + '.tmp')
        for stale in base.glob('.*.tmp'):
            shutil.rmtree(stale, ignore_errors=True)
        tmp.mkdir(mode=0o755)
        derived = [('stream/%s.%s' % (m, STREAM_EXT[item['kind']]), item['stream']) for m, item in pkg['media'].items()]
        for name, data in list(pkg['files'].items()) + derived:
            path = tmp / name
            path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            self._write(path, data)
        if final.exists():
            shutil.rmtree(final)
        os.replace(tmp, final)
        self._fsync_dir(base)
        if old:
            self._void_actions(state, app_id, stop=False)
            old['status'], old['grant'] = 'revoked', None
            self._registry(state, drop=app_id)
            self.save(state)
            need(self._stop_and_retire(state, app_id), 'app_stop_unconfirmed')
        manifest = pkg['manifest']
        state['installs'][app_id] = {
            'id': app_id, 'digest': pkg['digest'], 'declaration': pkg['declaration'], 'revision': manifest['revision'],
            'version': manifest['version'], 'name': manifest['name'], 'description': manifest['description'],
            'publisher': manifest['publisher'], 'capabilities': manifest['capabilities'], 'limits': manifest['limits'],
            'exceptions': list(manifest['exceptions']),
            'panel': pkg['panel'], 'store_revision': fetched['store_revision'],
            'media': {m: dict({k: v for k, v in item.items() if k != 'stream'},
                              sha256={part: hashlib.sha256(pkg['files'][item[key]]).hexdigest()
                                      for part, key in (('clip', 'file'), ('poster', 'poster')) if key in item},
                              stream_sha256=hashlib.sha256(item['stream']).hexdigest())
                      for m, item in pkg['media'].items()},
            'installation': secrets.token_hex(16), 'status': 'pending_consent', 'grant_revision': self._next_grant(state), 'grant': None}
        self.save(state)
        for other in base.iterdir():
            if other.name != pkg['digest']:
                shutil.rmtree(other, ignore_errors=True)
        self.audit('app.install', app=app_id, digest=pkg['digest'], revision=manifest['revision'])
        return state['installs'][app_id]

    def _check_space(self, row, exact=None):
        """Before download: a conservative early refusal from the archive size. At publication
        (exact given): the exact bytes to be written. The app being replaced still counts,
        because its files stay until the new install is published."""
        need_bytes = 3 * row['bytes'] if exact is None else exact
        used = sum(f.stat().st_size for f in (self.root / 'installed').rglob('*') if f.is_file() and not f.is_symlink())
        need(used + need_bytes <= INSTALLED_MAX, 'apps_storage_full')
        need(shutil.disk_usage(self.root).free >= need_bytes + FREE_RESERVE, 'apps_storage_full')

    @staticmethod
    def _next_grant(state):
        """Grant revisions come from one store-wide counter and are never reused, so a consent
        shown for one installation can never be replayed against another."""
        state['grant_counter'] = state.get('grant_counter', 0) + 1
        return state['grant_counter']

    def _get(self, state, app_id):
        need(type(app_id) is str and app_id in state['installs'], 'app_not_installed')
        return state['installs'][app_id]

    @staticmethod
    def consent_items(app):
        """Tier-3 items this install asks for: each needs its own owner approval with the password re-entered."""
        return [c for c in app['capabilities'] if c in P.TIER3_CAPABILITIES] + list(app.get('exceptions', []))

    def consent(self, app_id, grant_revision, approved=(), wording=None):
        """Grant the install. Tier-1/2 capabilities come with the grant; tier-3 capabilities and exceptions only
        if listed in approved (the route has re-checked the owner password for a non-empty list). The stored set
        is exactly what was approved and is dependency-closed: an exception needs its base capability granted."""
        state = self.state()
        app = self._get(state, app_id)
        need(app['status'] in ('pending_consent', 'revoked'), 'app_not_pending')
        need(type(grant_revision) is int and grant_revision == app['grant_revision'], 'app_grant_stale')
        items = self.consent_items(app)
        need(type(approved) in (list, tuple) and all(type(x) is str for x in approved) and len(set(approved)) == len(approved)
             and all(x in items for x in approved), 'app_consent_invalid')
        # Sensitive approvals are bound to the wording the owner actually saw: the page sends the version its
        # copy renders, and anything but the version this platform defines is refused (never silently upgraded).
        need(not approved or (type(wording) is int and wording == P.CONSENT_WORDING), 'app_consent_wording')
        capabilities = [c for c in app['capabilities'] if c not in P.TIER3_CAPABILITIES or c in approved]
        exceptions = [e for e in app.get('exceptions', []) if e in approved]
        need(all(any(c in capabilities for c in P.EXCEPTIONS[e]) for e in exceptions), 'app_consent_dependency')
        self.audit('app.grant', app=app_id, digest=app['digest'], grant_revision=grant_revision, capabilities=capabilities,
                   exceptions=exceptions)
        app['status'] = 'granted'
        app['grant'] = {'store': 'lumenos', 'publisher': app['publisher']['id'], 'id': app_id, 'digest': app['digest'],
                        'declaration': app['declaration'], 'installation': app['installation'],
                        'grant_revision': grant_revision, 'capabilities': capabilities, 'exceptions': exceptions,
                        'wording': wording if approved else None, 'limits': dict(app['limits'])}
        self._registry(state)
        self.save(state)
        return app

    def _try_audit(self, event, **fields):
        """Audit for authority REDUCTIONS (stop, revoke, uninstall): attempted, never a gate. A
        broken audit log must not stop the owner from stopping or turning an app off."""
        try:
            self.audit(event, **fields)
            return True
        except PackageError:
            return False

    def _reduce(self, state, app_id):
        """Drop the app's authority (grant, registry entries) and persist; then always try to
        stop its run. Returns (persisted, retired)."""
        app = state['installs'][app_id]
        persisted = True
        self._void_actions(state, app_id, stop=False)  # saved with the reduction just below
        try:
            app['status'], app['grant'] = 'revoked', None
            app['grant_revision'] = self._next_grant(state)
            self._registry(state)
            self.save(state)
        except (OSError, PackageError):
            persisted = False
            # Neither the fence nor the grant change reached the disk, so a commit would still
            # read the old state: the app's prepared plays are removed instead, as Stop does.
            # The callers never report success here (apps_state_unwritable), removed or not.
            self._drop_actions(app_id)
        try:
            retired = self._stop_and_retire(state, app_id)
        except PackageError:
            retired = False
        return persisted, retired

    def revoke(self, app_id):
        state = self.state()
        app = self._get(state, app_id)
        audited = self._try_audit('app.revoke', app=app_id, digest=app['digest'])
        persisted, retired = self._reduce(state, app_id)
        need(persisted, 'apps_state_unwritable')
        need(retired, 'app_stop_unconfirmed')
        return dict(app, audit_failed=not audited)

    def uninstall(self, app_id):
        state = self.state()
        self._get(state, app_id)
        audited = self._try_audit('app.uninstall', app=app_id)
        persisted, retired = self._reduce(state, app_id)
        need(persisted, 'apps_state_unwritable')
        # Files go only after the app's run is retired; otherwise it stays installed and revoked.
        need(retired, 'app_stop_unconfirmed')
        del state['installs'][app_id]
        self.save(state)
        shutil.rmtree(self.root / 'installed' / app_id, ignore_errors=True)
        return {'removed': True, 'audit_failed': not audited}

    def _registry(self, state, drop=None):
        """Rewrite media.json from granted installs only."""
        assets = {}
        for app_id, app in state['installs'].items():
            if app['status'] != 'granted' or app_id == drop or app['grant'] is None or app['grant']['digest'] != app['digest']:
                continue
            base = self.root / 'installed' / app_id / app['digest']
            for media_id, item in app['media'].items():
                if item['kind'] == 'overlay':
                    continue  # composed by the stage player (later slices), never a playable asset
                if item['kind'] == 'audio':
                    # The volume-scaled copy, never the package's original samples.
                    assets[asset_id(app_id, media_id)] = {'audio': str(base / 'stream' / (media_id + '.wav'))}
                else:
                    assets[asset_id(app_id, media_id)] = {'gc520': str(base / 'stream' / (media_id + '.h264')), 'fallback': str(base / item['file'])}
        self._json(self.root / 'media.json', {'schema': 1, 'assets': assets})

    # ------------------------------------------------------------ actions
    def _media_status(self):
        reply = self.media({'op': 'status'})
        need(reply.get('ok') is True, 'media_unavailable')
        return reply

    def _current_play(self, state, app_id, status=None):
        """The app's own run, if it is the one lumenos-media is running now (request-id fenced):
        its recorded play, or a start still pending (saved before the manager was asked)."""
        app = state['installs'].get(app_id, {})
        status = status or None
        for key in ('play', 'pending'):
            if app.get(key):
                status = status or self._media_status()
                found = self._live(app[key], status)
                if found:
                    return found
        return None

    @staticmethod
    def _live(play, status):
        # A pending start (saved before the manager was asked) has no instance yet: the request
        # id alone, which nobody else uses, identifies it.
        live = (status.get('state') in ('playing', 'stopping') and status.get('request_id') == play['request_id']
                and (play.get('instance') is None or status.get('instance') == play['instance']))
        if live and play.get('instance') is None:
            play = dict(play, instance=status.get('instance'))
        return play if live else None

    def _stop_and_retire(self, state, app_id):
        """Stop only the run this app started and wait until the manager reports it retired.
        Returns True when retired (or nothing of ours was running), False when unconfirmed."""
        play = self._current_play(state, app_id)
        if play is None:
            return True
        return self._retire(state, app_id, play)

    def _retire(self, state, app_id, play):
        reply = self.media({'op': 'stop', 'expect_request_id': play['request_id'], 'expect_instance': play['instance']})
        if not reply.get('ok') and 'not current' not in str(reply.get('error', '')):
            return False
        deadline = self.monotonic() + RETIRE_WAIT_S
        while self.monotonic() < deadline:
            status = self._media_status()
            if status.get('request_id') != play['request_id'] or status.get('instance') != play['instance'] or status.get('state') == 'idle':
                state.pop('unretired', None)
                return True
            self.sleep(0.2)
        # Unproven: remember it, refuse every new start until the manager shows it gone.
        state['unretired'] = dict(play, app=app_id)
        try:
            self.save(state)
        except OSError:
            pass
        return False

    def _void_actions(self, state, app_id, stop=True):
        """An owner Stop (and turning off, removing or replacing the app) also ends every play
        that was prepared but has not started: the app's action fence moves on, so a commit that
        arrives afterwards starts nothing. Callers hold the exclusive lock, as commit does, so a
        commit is either wholly before this (its run is then stopped by request id and its
        retirement awaited, as ever) or wholly after it (refused). Never raises and needs no
        audit: a stop must go on.
        stop=True (Stop itself, which changes nothing else a record is bound to): the fence is
        saved here and the app's prepared records are removed too, so the refusal does not rest
        on that save. Otherwise the caller saves the state, and the grant or install change it
        makes already voids the records (and removes them itself if that save fails).
        Returns whether the prepared plays are PROVEN ended: the moved fence is on disk, or every
        record of this app is known removed. Both are always attempted; when neither is proven
        the caller must not report the stop as done."""
        app = state['installs'].get(app_id)
        if app is not None:
            app['action_fence'] = app.get('action_fence', 0) + 1
        if not stop:
            return True
        try:
            self.save(state)
            saved = True
        except (OSError, PackageError):
            saved = False  # the records below are removed all the same
        return self._drop_actions(app_id) or saved

    def _drop_actions(self, app_id):
        """Remove every prepared action record of this app. Never raises. True only when it is
        proven that none is left that a commit could accept: the folder was listed, and every
        record in it was removed, belongs to another app, or is not a record at all."""
        try:
            paths = list(self.actions.iterdir())
        except FileNotFoundError:
            return True   # nothing was ever prepared
        except OSError:
            return False
        proven = True
        for path in paths:
            try:
                try:
                    record = json.loads(path.read_bytes()[:4096])
                except FileNotFoundError:
                    continue
                except OSError:
                    record = None   # cannot tell whose it is: it goes
                except ValueError:
                    continue        # not a record: commit refuses it and _prune_actions drops it
                if record is None or type(record) is not dict or record.get('app') == app_id:
                    path.unlink(missing_ok=True)
            except OSError:
                proven = False
        return proven

    def _authorize(self, state, app_id, verb, args):
        app = self._get(state, app_id)
        grant = app['grant']
        need(app['status'] == 'granted' and grant is not None and grant['digest'] == app['digest']
             and grant['declaration'] == app['declaration'] and grant['installation'] == app['installation']
             and grant['grant_revision'] == app['grant_revision'], 'app_not_granted')
        need(verb in ('media.play', 'media.stop'), 'app_verb_unknown')
        need(type(args) is dict, 'app_args_invalid')
        if verb == 'media.stop':
            need(args == {}, 'app_args_invalid')
            return app, None
        need(set(args) == {'media', 'surface'} and type(args['media']) is str, 'app_args_invalid')
        need('media:play' in grant['capabilities'], 'app_capability_missing')
        item = app['media'].get(args['media'])
        need(item is not None and item['kind'] != 'overlay', 'app_media_unknown')
        surface = 'audio' if item['kind'] == 'audio' else 'stage'
        need(args['surface'] == surface, 'app_surface_invalid')
        needed = 'display:card' if surface == 'audio' else 'display:stage'
        need(needed in app['capabilities'], 'app_capability_missing')
        need(needed in grant['capabilities'], 'app_grant_missing')   # requested, but the owner did not approve it
        # A DOM card cannot be proven visible over a native scanout plane, so app video never goes
        # to the native player here. The stage is the kiosk page: it shows the admitted clip muted
        # under the platform card, and the only thing started is the video's companion sound,
        # through the audio path. A video that names no sound has nothing to start.
        need(surface == 'audio' or self._sound(app, item) is not None, 'app_stage_unavailable')
        return app, item

    @staticmethod
    def _sound(app, item):
        """The admitted audio item a video names as its sound, or None."""
        sound = app['media'].get(item.get('sound')) if item['kind'] == 'video' else None
        return sound if sound is not None and sound['kind'] == 'audio' else None

    def _playable(self, app, media_id, item):
        """(media id, item) lumenos-media is asked to play for this action: the sound itself, or
        a video's companion sound."""
        return (media_id, item) if item['kind'] == 'audio' else (item['sound'], self._sound(app, item))

    @staticmethod
    def _play_exception(app, surface):
        # Called only after _authorize. Older grants keep the visible defaults.
        name = 'stage-without-card' if surface == 'stage' else 'sound-without-card'
        grant = app['grant']
        if (grant.get('wording') == P.CONSENT_WORDING and name in app.get('exceptions', [])
                and name in grant.get('exceptions', [])):
            return name
        return None

    def prepare(self, app_id, args, session):
        """One single-use platform action record for media.play (docs/app-store.md §9). Bound to
        the install digest, grant revision, exact args, the owner session, this boot and a
        monotonic expiry. Returns what the platform card needs plus the opaque token."""
        need(type(session) is dict and set(session) == {'session', 'epoch'} and type(session['session']) is str
             and P.HEX.fullmatch(session['session']) is not None and type(session['epoch']) is str and 0 < len(session['epoch']) <= 128, 'apps_request_invalid')
        state = self.state()
        app, item = self._authorize(state, app_id, 'media.play', args)
        self._prune_actions()
        token = secrets.token_hex(16)
        _, played = self._playable(app, args['media'], item)
        record = {'token': token, 'app': app_id, 'installation': app['installation'], 'digest': app['digest'], 'grant_revision': app['grant_revision'],
                  'fence': app.get('action_fence', 0),
                  'stream_sha256': played['stream_sha256'], 'clip_sha256': item['sha256']['clip'],
                  'args': {'media': args['media'], 'surface': args['surface']}, 'session': session['session'], 'epoch': session['epoch'],
                  'boot': self.boot_id(), 'expires': self.monotonic() + PREPARE_TTL_S, 'seconds': item['seconds']}
        self.actions.mkdir(mode=0o700, exist_ok=True)
        exception = self._play_exception(app, args['surface'])
        if exception:
            # A stage may become visible before commit. Log authorization durably
            # before giving control the privilege, even if playback later fails.
            self.audit('app.exception', actor='owner', app=app_id, installation=app['installation'],
                       grant_revision=app['grant_revision'], exception=exception, action='media.play',
                       media=args['media'], seconds=item['seconds'], outcome='authorized')
            record['exception'] = exception
        self._json(self.actions / token, record, 0o600)
        prepared = {'token': token, 'app': app_id, 'media': args['media'], 'surface': args['surface'], 'title': item['title'],
                    'app_name': app['name'], 'seconds': item['seconds'], 'ttl_s': int(item['seconds'] + CARD_GRACE_S + 0.999)}
        if exception:
            prepared['exception'] = exception
        if args['surface'] == 'stage':
            # The signed digests of the exact picture files this action is bound to: the web
            # serves the kiosk only bytes that match them.
            prepared['stage'] = {'clip_sha256': item['sha256']['clip'], 'poster_sha256': item['sha256'].get('poster')}
        return prepared

    def _prune_actions(self):
        """Drop expired or foreign-boot prepared actions; refuse when too many are live."""
        self.actions.mkdir(mode=0o700, exist_ok=True)
        live, now, boot = 0, self.monotonic(), self.boot_id()
        for path in self.actions.iterdir():
            try:
                record = json.loads(path.read_bytes()[:4096])
                fresh = record.get('boot') == boot and now < record.get('expires', 0)
            except (OSError, ValueError, AttributeError):
                fresh = False
            if fresh:
                live += 1
            else:
                path.unlink(missing_ok=True)
        need(live < ACTIONS_MAX, 'app_action_busy')

    def commit(self, app_id, token, session):
        """Consume a prepared record and start exactly what it names, or refuse."""
        need(type(token) is str and re.fullmatch(r'[0-9a-f]{32}', token) is not None, 'app_action_invalid')
        path = self.actions / token
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            raise PackageError('app_action_invalid') from None
        path.unlink(missing_ok=True)  # single use, whatever happens next
        need(record.get('app') == app_id and record.get('session') == (session or {}).get('session')
             and record.get('epoch') == (session or {}).get('epoch'), 'app_action_invalid')
        need(record.get('boot') == self.boot_id() and self.monotonic() < record.get('expires', 0), 'app_action_expired')
        state = self.state()
        app, item = self._authorize(state, app_id, 'media.play', record['args'])
        # Stopped (or turned off, removed, replaced) since it was prepared: read from the state
        # this commit holds the lock on, immediately before anything is asked of the manager.
        need(record.get('fence') == app.get('action_fence', 0), 'app_action_expired')
        need(record.get('exception') == self._play_exception(app, record['args']['surface']), 'app_action_expired')
        played_id, played = self._playable(app, record['args']['media'], item)
        need((app['installation'], app['digest'], app['grant_revision'], played['stream_sha256'], item['sha256']['clip']) ==
             (record['installation'], record['digest'], record['grant_revision'], record.get('stream_sha256'), record.get('clip_sha256')),
             'app_action_expired')
        unretired = state.get('unretired')
        if unretired:
            status = self._media_status()
            need(not (status.get('request_id') == unretired['request_id'] and status.get('instance') == unretired['instance']
                      and status.get('state') in ('playing', 'stopping')), 'media_unretired')
            state.pop('unretired')
        request_id = 'app-' + token
        self.audit('app.action', app=app_id, verb='media.play', media=record['args']['media'], digest=app['digest'],
                   exception=record.get('exception'))
        # Custody before execution: the intent is durable before the manager is asked, so a
        # later Stop finds the run whatever happens to the reply or to this process.
        play = {'request_id': request_id, 'instance': None, 'media': record['args']['media'], 'digest': app['digest']}
        app['pending'] = play  # beside any earlier play record, never over it
        self.save(state)
        try:
            # For the stage this is the companion sound, bounded by the picture's length; the
            # play record still names the video the owner pressed.
            reply = self.media({'op': 'start', 'request_id': request_id, 'asset_id': asset_id(app_id, played_id),
                                'deadline_s': min(P.CEILINGS['stageMaxS'] + 2, item['seconds'] + 1), 'lease_s': LEASE_S,
                                'sha256': played['stream_sha256']})
        except PackageError:
            # Reply lost: the run may exist. The pending record stays; Stop and status
            # reconcile it by request id.
            raise
        if not reply.get('ok'):
            app.pop('pending', None)
            try:
                self.save(state)
            except (OSError, PackageError):
                pass  # the pending record names a request the manager refused: harmless
            raise PackageError('media_busy' if 'owns the output' in str(reply.get('error', '')) else 'media_unavailable')
        instance = reply.get('instance')
        play['instance'] = instance if type(instance) is str else None
        try:
            need(play['instance'] is not None, 'media_unavailable')
            app['play'] = app.pop('pending')
            self.save(state)
        except (OSError, PackageError):
            # Started but not durably recorded: retire it now, fenced to exactly this run.
            self._retire(state, app_id, dict(play, instance=instance if type(instance) is str else None))
            raise PackageError('apps_state_unwritable') from None
        return {'app': app_id, 'media': record['args']['media'], 'request_id': request_id, 'instance': play['instance']}

    @staticmethod
    def _run(run):
        need(run is None or (type(run) is dict and set(run) == {'request_id', 'instance'}
                             and all(type(v) is str and 0 < len(v) <= 64 for v in run.values())), 'apps_request_invalid')
        return run

    def stop(self, app_id, run=None):
        """Stop this app's run, or only the named run (request id + manager instance) when a
        custody watcher asks: an old watcher can never stop a newer play. Works for any
        installed app and never waits on the audit log."""
        run = self._run(run)
        state = self.state()
        app = self._get(state, app_id)
        if run is not None:
            # Exactly the named run, carried all the way to the manager: never re-selected.
            record = next((p for p in (app.get('play'), app.get('pending'))
                           if p and p['request_id'] == run['request_id'] and p.get('instance') in (None, run['instance'])), None)
            live = self._live(dict(record, instance=run['instance']), self._media_status()) if record else None
            if live is None:
                return {'app': app_id, 'stopped': False, 'not_current': True}
            audited = self._try_audit('app.action', app=app_id, verb='media.stop')
            need(self._retire(state, app_id, live), 'app_stop_unconfirmed')
            return {'app': app_id, 'stopped': True, 'audit_failed': not audited}
        # The owner's Stop: nothing prepared before it may start after it. The run is always
        # stopped first; the stop is reported done only when that too is proven.
        voided = self._void_actions(state, app_id)
        audited = self._try_audit('app.action', app=app_id, verb='media.stop')
        need(self._stop_and_retire(state, app_id), 'app_stop_unconfirmed')
        need(voided, 'app_stop_unconfirmed')
        return {'app': app_id, 'stopped': True, 'audit_failed': not audited}

    def renew(self, app_id, run):
        """Extend this exact run’s lease while control confirms its playback conditions."""
        run = self._run(run)
        need(run is not None, 'apps_request_invalid')
        state = self.state()
        app = self._get(state, app_id)
        play = app.get('play')
        need(app['status'] == 'granted' and play and play['request_id'] == run['request_id'] and play.get('instance') == run['instance'], 'app_run_gone')
        reply = self.media({'op': 'renew', 'expect_request_id': run['request_id'], 'expect_instance': run['instance'], 'lease_s': LEASE_S})
        need(reply.get('ok') is True, 'app_run_gone')
        return {'renewed': True}

    # ------------------------------------------------------------ status
    def status(self):
        state, idx = self.state(), None
        try:
            idx = self.index(state)
        except PackageError:
            idx = None
        try:
            media_status = self._media_status()
        except PackageError:
            media_status = None
        installs = []
        for app_id, app in sorted(state['installs'].items()):
            row = {k: app[k] for k in ('id', 'version', 'name', 'description', 'publisher', 'status', 'capabilities', 'limits', 'panel', 'grant_revision')}
            row['exceptions'] = list(app.get('exceptions', []))
            row['consent_items'] = self.consent_items(app)
            row['consent_wording'] = P.CONSENT_WORDING
            grant = app['grant'] if app['status'] == 'granted' else None
            active = grant.get('exceptions', []) if grant and grant.get('wording') == P.CONSENT_WORDING else []
            row['granted'] = {'capabilities': list(grant['capabilities']), 'exceptions': list(active)} if grant else None
            row['media'] = [{'id': m, 'title': i['title'], 'kind': i['kind'], 'seconds': round(i['seconds'], 2), 'poster': 'poster' in i,
                             # A video the Mirror can show full screen: it names a companion sound.
                             'stage': self._sound(app, i) is not None}
                            for m, i in app['media'].items() if i['kind'] != 'overlay']
            row['playing'] = None
            play = self._current_play(state, app_id, media_status) if media_status else None
            if play and play['media'] in app['media']:
                item = app['media'][play['media']]
                row['playing'] = {'media': play['media'], 'surface': 'audio' if item['kind'] == 'audio' else 'stage', 'title': item['title']}
            installs.append(row)
        store = {'revision': idx['revision'] if idx else None, 'checked': (state.get('index') or {}).get('checked'),
                 'apps': [{k: r[k] for k in ('id', 'title', 'summary', 'version', 'publisher', 'capabilities', 'limits')} |
                          {'exceptions': list(r.get('exceptions', []))} |
                          {'installed': r['id'] in state['installs']} for r in (idx['apps'] if idx else [])]}
        return {'installs': installs, 'store': store}

    def media_file(self, app_id, media_id, part):
        """(content_type, absolute path) of a granted install's clip or poster for the owner."""
        state = self.state()
        app = self._get(state, app_id)
        need(app['status'] == 'granted', 'app_not_granted')
        item = app['media'].get(media_id)
        need(item is not None and item['kind'] != 'overlay' and part in ('clip', 'poster'), 'app_media_unknown')
        if part == 'poster':
            need('poster' in item, 'app_media_unknown')
            name, kind = item['poster'], item['poster_type']
        else:
            name, kind = item['file'], 'audio/wav' if item['kind'] == 'audio' else 'video/mp4'
        # The signed files.json digest the web must match on the exact bytes it serves.
        return kind, self.root / 'installed' / app_id / app['digest'] / name, item['sha256'][part]
