"""Owner Apps page routes. Owner cookie only; agent keys never reach them.

Every privilege decision (store trust, package admission, grants, which media an app may play)
is made by the fixed root apps helper (/run/lumenos-control-apps.sock, apps-helper.py). This
process only shows the platform's own card around playback, using the publisher name
"app_<id>" (agent key ids are 32 hex characters, so the two never collide).
"""
import asyncio
import importlib.util
import json
import re
import hashlib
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
STAGE = _shared('lumenos_apps_stage', 'apps_stage.py')
SOCKET = '/run/lumenos-control-apps.sock'
APPS_ROOT = Path('/var/lib/lumenos/apps/installed')
OWNER_UID = 0  # the apps helper writes installs as root
CLIP_MAX = 64 * 1024 * 1024
CUSTODY_POLL_S = 0.5
BAD_REQUEST = {'apps_request_invalid', 'app_id_invalid', 'app_args_invalid', 'app_verb_unknown', 'app_surface_invalid'}
NOT_FOUND = {'app_not_installed', 'app_not_in_store', 'app_media_unknown'}
CONFLICT = {'app_display_busy', 'app_stage_unavailable', 'media_unretired', 'app_publisher_changed', 'apps_storage_full', 'app_action_invalid', 'app_action_expired', 'app_stop_unconfirmed', 'app_card_not_visible', 'display_not_awake', 'app_not_granted', 'app_not_pending', 'app_grant_stale', 'media_busy', 'store_not_checked', 'store_index_rollback',
            'store_index_conflict', 'app_revision_rollback', 'app_revision_conflict', 'app_capability_missing',
            'app_grant_missing', 'app_consent_invalid', 'app_consent_dependency', 'app_consent_wording'}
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
            'media': row.get('media', []), 'playing': row.get('playing'),
            # Tier-3 consent lines (each approved separately, password re-entered) and what the owner granted.
            'exceptions': row.get('exceptions', []), 'consent_items': row.get('consent_items', []), 'granted': row.get('granted'),
            'consent_wording': row.get('consent_wording')}


def card_publisher(control, validate):
    """The platform's own playback card for an app, through the display core's rules: one
    foreground (regions-v2, the same retirement /v1/show applies, audited as display.retire),
    and clears scoped to the exact (publisher, id, revision) an action created."""
    def show(app_id, action, wait_s=0):
        """wait_s: extra life while the receipt is awaited, so the wait never shortens the run. It
        is part of the published ttl_s (a renderer refuses a frame whose remaining time exceeds
        its ttl_s); started() re-arms the card to the run's own length once the sound has begun."""
        publisher = 'app_' + app_id
        run_s = max(5, min(action['ttl_s'], 60))
        value = validate({'schema': 1, 'id': 'playing', 'type': 'text', 'placement': 'card' if action['surface'] == 'audio' else 'stage',
                          'ttl_s': run_s + wait_s, 'replace': True, 'dismissible': False,
                          'title': '%s is playing' % action['app_name'], 'source': '%s app' % action['app_name'],
                          'content': {'body': '%s\n\n%s' % (action['title'], STOP_HINT)}})
        control.expire()
        STAGE.drop(control)  # a new foreground card retires whatever was staged
        key = (publisher, 'playing')
        before, revisions, seq = dict(control.messages), dict(control.revisions), control.seq
        control.messages = {k: r for k, r in control.messages.items() if r['message']['placement'] == 'toast' and k != key}
        revision = control.revisions.get(key, 0) + 1
        control.revisions[key] = revision
        control.messages[key] = {'publisher': publisher, 'revision': revision, 'expires': control.clock() + value['ttl_s'], 'message': value,
                                  'run_s': run_s}
        control.seq += 1
        try:
            now = control.utc()
            with control.tokens.db:
                for retired in before.keys() - control.messages.keys():
                    control.tokens.audit(now, 'display.retire', retired[0] + '/' + retired[1])
                control.tokens.audit(now, 'display.show', publisher)
        except Exception:
            control.messages, control.revisions, control.seq = before, revisions, seq
            raise
        return revision

    def clear(app_id, revision=None):
        key = ('app_' + app_id, 'playing')
        STAGE.drop(control, key[0], revision)  # the staged picture goes with its card
        row = control.messages.get(key)
        if row is not None and (revision is None or row['revision'] == revision):
            del control.messages[key]
            control.seq += 1

    def started(app_id, revision):
        """The run began now: this card lasts its own length from here, however long the receipt took."""
        row = control.messages.get(('app_' + app_id, 'playing'))
        if row is not None and row['revision'] == revision and not row.get('started'):
            # Only the expiry moves, and only earlier. The published message stays as it is: the
            # kiosk page refuses a frame whose message changed under an unchanged revision, and
            # ttl_s (run + wait) still bounds the time left.
            row['started'] = True
            row['expires'] = min(row['expires'], control.clock() + row['run_s'])
            control.seq += 1
    return show, clear, started


def install(app, control, *, web, need, Refused, body, same_origin, cookie, hashed, validate, awake, confirm_card, card_visible, client=None, exception_refusal=lambda: 'display_not_awake'):
    """awake(): the display is known lit. confirm_card(publisher, id, revision[, timeout_s]) -> awaitable bool:
    a fresh renderer ACK shows exactly that card on glass; card_visible(...) -> bool is the same
    check, now, for the custody of a running play."""
    client = client or Client()
    watchers = set()
    show_card, clear_card, card_started = card_publisher(control, validate)

    def refused(exc):
        code = str(exc)
        status = 400 if code in BAD_REQUEST else 404 if code in NOT_FOUND else 409 if code in CONFLICT else \
            503 if code == 'app_admission_unavailable' else 422 if code.startswith(('app_', 'package_', 'signature_', 'store_url', 'store_publisher')) else 503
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

    def try_audit(event, subject):
        """For authority reductions: written after the cleanup ran, never a gate on it."""
        try:
            audit(event, subject)
        except Exception:
            pass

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

    # Invalidate in-flight preparation before a late file read can show a
    # revoked picture. The store independently fences each commit and run.
    preparing = set()

    def invalidate(target):
        preparing.difference_update({key for key in preparing if key[0] == target})

    async def store_install(request):
        await control.owner(request, True)
        value = await body(request)
        need(set(value) == {'id'} and type(value['id']) is str and P.APP_ID.fullmatch(value['id']) is not None, 400, 'apps_request_invalid')
        control.rate('apps-install', 6, 60)
        audit('apps.install', value['id'])
        installed = (await helper({'op': 'store.install', 'id': value['id']}))['install']
        if installed['status'] == 'pending_consent':
            invalidate(value['id'])
            clear_card(value['id'])
        return web.json_response({'installed': await one(value['id'])})

    async def consent(request):
        owner = await control.owner(request, True)
        target, value = app_id(request), await body(request)
        need(type(value) is dict and {'grant_revision'} <= set(value) <= {'grant_revision', 'approved', 'password', 'wording'}
             and type(value['grant_revision']) is int, 400, 'apps_request_invalid')
        approved = value.get('approved', [])
        need(type(approved) is list and len(approved) <= 8 and all(type(x) is str and len(x) <= 40 for x in approved), 400, 'apps_request_invalid')
        need(approved or not {'password', 'wording'} & set(value), 400, 'apps_request_invalid')
        # The consent wording version the page rendered; the store refuses any but the current one.
        need(not approved or type(value.get('wording')) is int, 400, 'apps_request_invalid')
        if approved:
            # Tier 3 (stage, camera, exceptions): the owner re-enters the password, as for allowing a sensor.
            need(type(value.get('password')) is str, 401, 'apps_password_required')
            epoch = await control.password(value['password'], peer=request.remote or 'unknown', priority=owner.get('auth_ticket'), owner=True)
            need(epoch == owner['epoch'] and control.sessions.get(hashed(request.cookies.get(cookie, ''))) is owner, 401, 'owner_session_expired')
        audit('apps.grant', target)
        await helper({'op': 'consent', 'id': target, 'grant_revision': value['grant_revision'], 'approved': approved,
                      **({'wording': value['wording']} if approved else {})})
        return web.json_response({'installed': await one(target)})

    # Stop, turn off and remove only reduce authority: a live cookie plus Origin/CSRF is enough
    # (control.local_owner, no PAM dependency), and the cleanup runs before any audit write.
    async def revoke(request):
        control.local_owner(request)
        target = app_id(request)
        need(await body(request) == {}, 400, 'apps_request_invalid')
        try:
            invalidate(target)
            await helper({'op': 'revoke', 'id': target})
        finally:
            clear_card(target)
            try_audit('apps.revoke', target)
        return web.json_response({'installed': await one(target)})

    async def remove(request):
        control.local_owner(request)
        target = app_id(request)
        try:
            invalidate(target)
            await helper({'op': 'uninstall', 'id': target})
        finally:
            clear_card(target)
            try_audit('apps.uninstall', target)
        return web.json_response({'removed': True})

    async def action(request):
        control.local_owner(request)
        target, value = app_id(request), await body(request)
        need(set(value) == {'verb', 'args'} and value['verb'] in ('media.play', 'media.stop') and type(value['args']) is dict, 400, 'apps_request_invalid')
        if value['verb'] == 'media.stop':
            need(value['args'] == {}, 400, 'apps_request_invalid')
            try:
                invalidate(target)
                await helper({'op': 'stop', 'id': target})
            finally:
                clear_card(target)
            return web.json_response({'installed': await one(target)})
        owner = await control.owner(request, True)
        control.rate('apps-action', 30, 60)
        session = {'session': hashed(request.cookies.get(cookie, '')), 'epoch': str(owner['epoch'])}
        need(awake(), 409, 'display_not_awake')
        key = (target, object())
        preparing.add(key)
        try:
            prepared = (await helper({'op': 'prepare', 'id': target, 'args': value['args'], 'session': session}))['action']
            staged = await stage_files(target, prepared) if prepared['surface'] == 'stage' else None
            need(key in preparing and control.sessions.get(session['session']) is owner, 409, 'app_action_expired')
        finally:
            preparing.discard(key)
        exception = prepared.get('exception')
        cardless = prepared['surface'] == 'audio' and exception == 'sound-without-card'
        picture_only = staged is not None and exception == 'stage-without-card'
        def display_refusal():
            if cardless or picture_only:
                return exception_refusal()
            return None if awake() else 'display_not_awake'

        reason = display_refusal()
        need(reason is None, 409, reason)
        # A stage card waits longer for its receipt (the page paints the picture first); that wait
        # is added to the card's life and taken back when the sound starts, so the run keeps its
        # full length. A sound card is exactly as before.
        wait_s = STAGE.CARD_WAIT_S if staged is not None else None
        revision = None if cardless else show_card(target, prepared, wait_s or 0)
        started = None
        # Without a card there is no revision to witness a Stop during commit.
        if cardless:
            preparing.add(key)
        try:
            if staged is not None:
                # Same step as the card: the kiosk can fetch the picture only for this revision.
                STAGE.hold(control, 'app_' + target, revision, prepared['seconds'], *staged, without_card=picture_only)
            # A stage card is confirmed only by a receipt that says the page's full-screen layer is
            # painted: a page without that layer shows the text card alone, and that is not the stage.
            need(cardless or await (confirm_card('app_' + target, 'playing', revision) if wait_s is None else
                        confirm_card('app_' + target, 'playing', revision, wait_s, stage=True)), 409, 'app_card_not_visible')
            # A receipt can arrive after Stop, or after another card retired this one: the card
            # (and the staged picture) must still be the display's, here and at the commit.
            need(cardless or still_shown(target, revision, staged is not None), 409, 'app_card_not_visible')
            reason = display_refusal()
            if reason == 'app_display_busy':
                raise Refused(409, reason)
            need(reason is None and control.sessions.get(hashed(request.cookies.get(cookie, ''))) is owner, 409, 'app_action_expired')
            # Redundant with the check two lines up for as long as nothing between them awaits
            # (nothing does today, so no test can tell them apart). Kept as the last statement
            # before the commit so that an await added above it later cannot reopen the gap.
            need(cardless or still_shown(target, revision, staged is not None), 409, 'app_card_not_visible')
            started = (await helper({'op': 'commit', 'id': target, 'token': prepared['token'], 'session': session}))['action']
            if wait_s is not None:
                card_started(target, revision)
        finally:
            interrupted = cardless and key not in preparing
            preparing.discard(key)
            if started is None and revision is not None:
                clear_card(target, revision)
        run = {'request_id': started['request_id'], 'instance': started['instance']}
        # The helper commit was awaited: the same conditions again, now that the sound has started.
        # The card went (Stop, turned off, another card), the display slept or the session ended
        # meanwhile: this run has nothing to stand behind it. Stop exactly it, and never answer
        # that it is playing.
        lost = ('app_action_expired' if interrupted else
                'app_card_not_visible' if not cardless and not still_shown(target, revision, staged is not None) else
                display_refusal())
        if not lost and control.sessions.get(session['session']) is not owner:
            lost = 'app_action_expired'
        if lost:
            try:
                await asyncio.shield(fenced_stop(target, run))
            finally:
                if revision is not None:
                    clear_card(target, revision)
            raise Refused(409, lost)
        task = asyncio.create_task(custody(target, run, revision, hashed(request.cookies.get(cookie, '')), owner, prepared['ttl_s'],
                                           staged is not None, display_refusal))
        watchers.add(task)
        task.add_done_callback(watchers.discard)
        return web.json_response({'installed': await one(target)})

    def still_shown(target, revision, stage):
        """The card an action published is still the display's, and for the stage its picture is
        still the held run."""
        control.expire()
        row = control.messages.get(('app_' + target, 'playing'))
        # The stage half is a backstop, not a distinct interleaving: every path that drops the
        # held run (clear, a new card, expiry, retirement) also removes or replaces this card
        # revision, which the first half already catches. It is here so that a stage sound can
        # never start without its picture held, whatever is changed around it later.
        return (row is not None and row['revision'] == revision
                and (not stage or STAGE.holds(control, 'app_' + target, revision)))

    async def custody(target, run, revision, session_key, owner, ttl_s, stage, display_refusal):
        """For as long as THIS run lasts (its request id + manager instance): any required card must stay
        on glass (fresh renderer ACK of this exact revision and display generation), the display
        awake and the owner session live. While they hold, the run's short lumenos-media lease
        is renewed; if this task, the helper or the whole control process stops, the lease
        lapses and the manager stops the sound on its own. Losing any condition, or being
        cancelled, stops exactly this run (never a newer one) and takes this card down."""
        end = time.monotonic() + ttl_s
        stop = True
        try:
            while time.monotonic() < end:
                await asyncio.sleep(CUSTODY_POLL_S)
                # For the stage, the receipt must keep saying the full-screen layer is painted.
                held = ((revision is None or (card_visible('app_' + target, 'playing', revision, stage=True) if stage else
                         card_visible('app_' + target, 'playing', revision))) and display_refusal() is None
                        and control.sessions.get(session_key) is owner)
                if not held:
                    break
                try:
                    await helper({'op': 'renew', 'id': target, 'run': run})
                except Refused:
                    stop = False  # the run already ended (or was replaced): nothing of ours plays
                    return
            await fenced_stop(target, run)
            stop = False
        except asyncio.CancelledError:
            raise
        finally:
            if stop:
                # Cancelled (shutdown, task loss): still try to stop exactly this run. The lease
                # covers the case where even this cannot run.
                try:
                    await asyncio.wait_for(asyncio.shield(fenced_stop(target, run)), 5)
                except BaseException:
                    pass
            if revision is not None:
                clear_card(target, revision)

    async def stage_files(target, prepared):
        """(clip, poster, poster type) of a prepared stage action: each read once through the
        checked path and matched to the signed digest the helper bound into the action."""
        bound = prepared.get('stage')
        need(type(bound) is dict and set(bound) == {'clip_sha256', 'poster_sha256'}, 503, 'apps_reply_invalid')
        loaded = {}
        for part in ('clip', 'poster'):
            if bound[part + '_sha256'] is None:
                need(part == 'poster', 503, 'apps_reply_invalid')
                continue
            kind, data = await media_bytes(target, prepared['media'], part, expect=bound[part + '_sha256'],
                                           limit=STAGE.CLIP_MAX if part == 'clip' else STAGE.POSTER_MAX)
            need(kind == 'video/mp4' if part == 'clip' else kind in STAGE.POSTER_TYPES, 503, 'apps_reply_invalid')
            loaded[part] = (kind, data)
        # The kiosk proxy forwards a bounded reply; a longer clip is not staged at all (refused
        # on the file's size, before it is read).
        need(len(loaded['clip'][1]) <= STAGE.CLIP_MAX, 409, 'app_stage_unavailable')
        poster_type, poster = loaded.get('poster', (None, None))
        return loaded['clip'][1], poster, poster_type

    async def media_bytes(target, media_id, part, expect=None, limit=None):
        found = await helper({'op': 'media_file', 'id': target, 'media': media_id, 'part': part})
        path = Path(found['path'])
        need(found['type'] in ('image/webp', 'image/jpeg', 'video/mp4', 'audio/wav') and sys.modules[__name__].APPS_ROOT / target in path.parents
             and type(found.get('sha256')) is str and P.HEX.fullmatch(found['sha256']) is not None, 503, 'apps_reply_invalid')
        need(expect is None or found['sha256'] == expect, 409, 'app_action_expired')
        # One read of one checked inode, matched to the signed digest: what is served is exactly
        # what was admitted, whatever happens to the path afterwards.
        try:
            return found['type'], await asyncio.to_thread(read_media, path, found['sha256'], limit)
        except TooLarge:
            raise Refused(409, 'app_stage_unavailable') from None
        except (P.PackageError, OSError):
            raise Refused(503, 'apps_reply_invalid') from None

    async def fenced_stop(target, run):
        try:
            await helper({'op': 'stop', 'id': target, 'run': run})
        except Refused:
            pass

    async def media(request):
        same_origin(request)
        await control.owner(request)
        target, media_id, part = app_id(request), request.match_info['media'], request.match_info['part']
        need(P.MEDIA_ID.fullmatch(media_id) is not None and part in ('clip', 'poster'), 404, 'app_media_unknown')
        kind, data = await media_bytes(target, media_id, part)
        return ranged(web, request, data, kind)

    app.router.add_get('/owner/apps', read)
    app.router.add_post('/owner/apps/store/refresh', refresh)
    app.router.add_post('/owner/apps/store/install', store_install)
    app.router.add_post('/owner/apps/{app}/consent', consent)
    app.router.add_post('/owner/apps/{app}/revoke', revoke)
    app.router.add_post('/owner/apps/{app}/actions', action)
    app.router.add_delete('/owner/apps/{app}', remove)
    app.router.add_get('/owner/apps/{app}/media/{media}/{part}', media)
    return {'clear': clear_card}


def ranged(web, request, data, content_type):
    """Serve bytes with single-range support (iOS Safari plays video only with Range)."""
    headers = {'Content-Type': content_type, 'Cache-Control': 'no-store', 'Content-Disposition': 'inline', 'Accept-Ranges': 'bytes'}
    spec = request.headers.get('Range')
    if spec is None:
        return web.Response(body=data, headers=headers)
    match = re.fullmatch(r'bytes=(\d*)-(\d*)', spec.strip())
    size = len(data)
    if match and match.group(1):
        start, end = int(match.group(1)), int(match.group(2)) if match.group(2) else size - 1
    elif match and match.group(2):
        start, end = max(0, size - int(match.group(2))), size - 1
    else:
        start, end = 1, 0
    if not (0 <= start <= end) or start >= size:
        return web.Response(status=416, headers={'Content-Range': 'bytes */%d' % size, 'Cache-Control': 'no-store'})
    end = min(end, size - 1)
    headers['Content-Range'] = 'bytes %d-%d/%d' % (start, end, size)
    return web.Response(status=206, body=data[start:end + 1], headers=headers)


class TooLarge(Exception):
    """A file within the platform's bounds, but over the caller's own limit."""


def read_media(path, digest, limit=None):
    """limit: the caller's own size bound, checked on the open file before any byte is read."""
    check_media(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if limit is not None and stat.S_ISREG(info.st_mode) and info.st_size > limit:
            raise TooLarge()
        P.need(stat.S_ISREG(info.st_mode) and info.st_size <= CLIP_MAX and info.st_uid == sys.modules[__name__].OWNER_UID
               and not info.st_mode & 0o022, 'apps_reply_invalid')
        chunks, left = [], info.st_size
        while left > 0:
            chunk = os.read(fd, min(left, 1 << 20))
            P.need(bool(chunk), 'apps_reply_invalid')
            chunks.append(chunk)
            left -= len(chunk)
    finally:
        os.close(fd)
    data = b''.join(chunks)
    P.need(hashlib.sha256(data).hexdigest() == digest, 'apps_reply_invalid')
    return data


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
