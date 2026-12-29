"""Owner Apps page routes. Owner cookie only; agent keys never reach them.

Every privilege decision (store trust, package admission, grants, which media an app may play)
is made by the fixed root apps helper (/run/lumenos-control-apps.sock, apps-helper.py). This
process only shows the platform's own card around playback, using the publisher name
"app_<id>" (agent key ids are 32 hex characters, so the two never collide).
"""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import secrets
import socket
import stat
import struct
import sys
import time


def _shared(name, file):
    """Load a sibling module once under a fixed name so every importer shares its classes."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


P = _shared('lumenos_apps_package', 'apps_package.py')
SOCKET = '/run/lumenos-control-apps.sock'
APPS_ROOT = Path('/var/lib/lumenos/apps/installed')
OWNER_UID = 0  # the apps helper writes installs as root
CLIP_MAX = 64 * 1024 * 1024
BAD_REQUEST = {'apps_request_invalid', 'app_id_invalid', 'app_args_invalid', 'app_verb_unknown', 'app_surface_invalid'}
NOT_FOUND = {'app_not_installed', 'app_not_in_store', 'app_media_unknown'}
CONFLICT = {'app_not_granted', 'app_not_pending', 'app_grant_stale', 'media_busy', 'store_not_checked', 'store_index_rollback',
            'store_index_conflict', 'app_revision_rollback', 'app_revision_conflict', 'app_capability_missing'}
STOP_HINT = 'Stop it from the Apps page on your phone.'


class Client:
    """The root apps helper: one JSON line each way, root peer only."""
    def __init__(self, path=SOCKET):
        self.path = path

    def _request(self, value):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            deadline = time.monotonic() + 290
            conn.settimeout(5)
            conn.connect(self.path)
            P.need(struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] == 0, 'apps_peer_refused')
            conn.sendall((json.dumps(value, separators=(',', ':')) + '\n').encode())
            raw = b''
            while b'\n' not in raw and len(raw) <= 1024 * 1024:
                left = deadline - time.monotonic()
                P.need(left > 0, 'apps_unavailable')
                conn.settimeout(left)
                chunk = conn.recv(65536)
                if not chunk:
                    break
                raw += chunk
        P.need(raw.endswith(b'\n') and raw.count(b'\n') == 1, 'apps_reply_invalid')
        reply = P.strict_json(raw[:-1], 1024 * 1024)
        P.need(type(reply.get('ok')) is bool, 'apps_reply_invalid')
        if not reply['ok']:
            code = reply.get('error')
            raise P.PackageError(code if type(code) is str and len(code) < 120 else 'apps_unavailable')
        reply.pop('ok')
        return reply

    async def request(self, value):
        return await asyncio.to_thread(self._request, value)


def installed_view(row):
    """Helper install row -> the owner page's Installed shape (app text stays plain data)."""
    return {'install': row['id'], 'id': row['id'], 'title': row['name'], 'description': row['description'], 'version': row['version'],
            'publisher': row['publisher']['name'], 'status': row['status'], 'capabilities': row['capabilities'],
            'limits': row['limits'], 'grant_revision': row['grant_revision'],
            'panel': row['panel'] if row['status'] == 'granted' else None,
            'media': row.get('media', []), 'playing': row.get('playing')}


def card_publisher(control, validate):
    """The platform's own playback card for an app, in the card/stage lane."""
    def show(app_id, action):
        publisher = 'app_' + app_id
        surface = action['surface']
        value = validate({'schema': 1, 'id': 'playing', 'type': 'text', 'placement': 'card' if surface == 'audio' else 'stage',
                          'ttl_s': max(5, min(action['ttl_s'], 60)), 'replace': True, 'dismissible': False,
                          'title': '%s is playing' % action['app_name'], 'source': '%s app' % action['app_name'],
                          'content': {'body': '%s\n\n%s' % (action['title'], STOP_HINT)}})
        control.expire()
        key = (publisher, 'playing')
        control.messages.pop(key, None)
        control.messages = {k: r for k, r in control.messages.items() if r['message']['placement'] == 'toast'}
        revision = control.revisions.get(key, 0) + 1
        control.revisions[key] = revision
        control.messages[key] = {'publisher': publisher, 'revision': revision, 'expires': control.clock() + value['ttl_s'], 'message': value}
        control.seq += 1

    def clear(app_id):
        before = len(control.messages)
        control.messages = {k: r for k, r in control.messages.items() if k[0] != 'app_' + app_id}
        if len(control.messages) != before:
            control.seq += 1
    return show, clear


def install(app, control, *, web, need, Refused, body, same_origin, cookie, hashed, validate, client=None):
    client = client or Client()
    show_card, clear_card = card_publisher(control, validate)

    def refused(exc):
        code = str(exc)
        status = 400 if code in BAD_REQUEST else 404 if code in NOT_FOUND else 409 if code in CONFLICT else \
            422 if code.startswith(('app_', 'package_', 'signature_', 'store_url', 'store_publisher')) else 503
        return Refused(status, code)

    async def helper(value):
        try:
            return await client.request(value)
        except P.PackageError as exc:
            raise refused(exc) from None
        except (OSError, TimeoutError, ValueError):
            raise Refused(503, 'apps_unavailable') from None

    def audit(event, subject):
        with control.tokens.db:
            control.tokens.audit(control.utc(), event, subject)

    async def listing(status=None):
        status = status or await helper({'op': 'status'})
        store = status['store']
        return {'schema': 1, 'store': {'revision': store['revision'],
                                       'checked_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(store['checked'])) if store.get('checked') else None,
                                       'error': None, 'apps': store['apps']},
                'installed': [installed_view(row) for row in status['installs']]}

    async def one(app_id):
        rows = [r for r in (await listing())['installed'] if r['install'] == app_id]
        need(rows, 404, 'app_not_installed')
        return rows[0]

    def app_id(request):
        value = request.match_info['app']
        need(P.APP_ID.fullmatch(value) is not None, 404, 'app_not_installed')
        return value

    async def read(request):
        same_origin(request)
        await control.owner(request)
        return web.json_response(await listing())

    async def refresh(request):
        await control.owner(request, True)
        need(await body(request) == {}, 400, 'apps_request_invalid')
        control.rate('apps-store', 12, 60)
        try:
            status = await helper({'op': 'store.refresh'})
        except Refused as exc:
            value = await listing()
            value['store']['error'] = exc.code
            return web.json_response(value, status=exc.status)
        return web.json_response(await listing(status))

    async def store_install(request):
        await control.owner(request, True)
        value = await body(request)
        need(set(value) == {'id'} and type(value['id']) is str and P.APP_ID.fullmatch(value['id']) is not None, 400, 'apps_request_invalid')
        control.rate('apps-install', 6, 60)
        audit('apps.install', value['id'])
        await helper({'op': 'store.install', 'id': value['id']})
        return web.json_response({'installed': await one(value['id'])})

    async def consent(request):
        await control.owner(request, True)
        target, value = app_id(request), await body(request)
        need(set(value) == {'grant_revision'} and type(value['grant_revision']) is int, 400, 'apps_request_invalid')
        audit('apps.grant', target)
        await helper({'op': 'consent', 'id': target, 'grant_revision': value['grant_revision']})
        return web.json_response({'installed': await one(target)})

    async def revoke(request):
        await control.owner(request, True)
        target = app_id(request)
        need(await body(request) == {}, 400, 'apps_request_invalid')
        audit('apps.revoke', target)
        await helper({'op': 'revoke', 'id': target})
        clear_card(target)
        return web.json_response({'installed': await one(target)})

    async def remove(request):
        await control.owner(request, True)
        target = app_id(request)
        audit('apps.uninstall', target)
        await helper({'op': 'uninstall', 'id': target})
        clear_card(target)
        return web.json_response({'removed': True})

    async def action(request):
        await control.owner(request, True)
        target, value = app_id(request), await body(request)
        need(set(value) == {'verb', 'args'} and value['verb'] in ('media.play', 'media.stop') and type(value['args']) is dict, 400, 'apps_request_invalid')
        control.rate('apps-action', 30, 60)
        if value['verb'] == 'media.stop':
            await helper({'op': 'act', 'id': target, 'verb': 'media.stop', 'args': {}, 'request_id': 'stop-' + secrets.token_hex(8)})
            clear_card(target)
            return web.json_response({'installed': await one(target)})
        checked = (await helper({'op': 'check', 'id': target, 'verb': 'media.play', 'args': value['args']}))['action']
        # The platform card goes up before any sound or picture; a failed start takes it down.
        show_card(target, checked)
        try:
            await helper({'op': 'act', 'id': target, 'verb': 'media.play', 'args': value['args'], 'request_id': 'play-' + secrets.token_hex(8)})
        except Refused:
            clear_card(target)
            raise
        return web.json_response({'installed': await one(target)})

    async def media(request):
        same_origin(request)
        await control.owner(request)
        target, media_id, part = app_id(request), request.match_info['media'], request.match_info['part']
        need(P.MEDIA_ID.fullmatch(media_id) is not None and part in ('clip', 'poster'), 404, 'app_media_unknown')
        found = await helper({'op': 'media_file', 'id': target, 'media': media_id, 'part': part})
        path = Path(found['path'])
        need(found['type'] in ('image/webp', 'image/jpeg', 'video/mp4', 'audio/wav') and sys.modules[__name__].APPS_ROOT / target in path.parents, 503, 'apps_reply_invalid')
        await asyncio.to_thread(check_media, path)
        # FileResponse serves Range requests, which iOS Safari needs to play video at all.
        return web.FileResponse(path, headers={'Content-Type': found['type'], 'Cache-Control': 'no-store', 'Content-Disposition': 'inline'})

    app.router.add_get('/owner/apps', read)
    app.router.add_post('/owner/apps/store/refresh', refresh)
    app.router.add_post('/owner/apps/store/install', store_install)
    app.router.add_post('/owner/apps/{app}/consent', consent)
    app.router.add_post('/owner/apps/{app}/revoke', revoke)
    app.router.add_post('/owner/apps/{app}/actions', action)
    app.router.add_delete('/owner/apps/{app}', remove)
    app.router.add_get('/owner/apps/{app}/media/{media}/{part}', media)
    return {'clear': clear_card}


def check_media(path):
    root, owner = sys.modules[__name__].APPS_ROOT, sys.modules[__name__].OWNER_UID
    """Every component from the install root down is root-owned, not a symlink, not group or
    world writable; the file is regular and bounded."""
    current = path
    while True:
        info = os.lstat(current)
        P.need(not stat.S_ISLNK(info.st_mode) and info.st_uid == owner and not info.st_mode & 0o022, 'apps_reply_invalid')
        if current == root:
            break
        P.need(current != current.parent, 'apps_reply_invalid')
        current = current.parent
    info = os.lstat(path)
    P.need(stat.S_ISREG(info.st_mode) and info.st_size <= CLIP_MAX, 'apps_reply_invalid')
