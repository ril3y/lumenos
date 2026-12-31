"""Owner camera "Look in" live view: the owner session watches the Mirror's camera, live only.

The rule this module exists to keep: the camera is never viewed without the platform sign
"Camera is being viewed" proven on the Mirror's screen, and there is no way to hide it.

- The sign is an ordinary foreground card of the display core, publisher `platform_camera`
  (agent key ids are 32 hex characters and app publishers are `app_<id>`, so nothing else can
  publish under that name). It is proven by the renderer's receipt over the kiosk socket
  (indicator.acknowledge / card_visible), the same receipt the app stage uses.
- The camera helper socket is connected only after that receipt, and every frame handed to the
  owner's browser re-checks the receipt and that the display is known awake.
- One view, one stream consumer, the owner session that started it. Frames live in memory (the
  latest one only); nothing is written to disk. The only file is the one-second wake feed the
  dimmer reads so the screen is lit while a view is starting or held.
- Losing any condition ends the view: helper socket closed, card taken down, wake feed stopped,
  `camera.view.end` audited with the reason.
"""
import asyncio
import importlib.util
import json
import math
from pathlib import Path
import secrets
import socket
import struct


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FEED = _load('camera_view_face_sleep', 'face_sleep.py')

SOCKET = '/run/lumenos-control-camera.sock'
FEED_PATH = Path('/run/lumenos-control/camera-view.json')
PUBLISHER = 'platform_camera'
CARD_ID = 'viewing'
TITLE = 'Camera is being viewed'
BODY = 'The owner is looking in through the camera now.'
LEASE_S = 6               # the page renews every 2 s
MAX_S = 600               # one view never lasts longer
CARD_WAIT_S = 8           # the screen may have to wake before the renderer can paint the sign
CARD_TTL_S = MAX_S + CARD_WAIT_S + 10
CARD_LINGER_S = 3         # the sign outlasts the helper's ffmpeg (hang-up poll 0.5 s, TERM, 1 s, KILL)
CONNECT_TIMEOUT_S = 5     # helper connect, and again its one reply line
FIRST_FRAME_S = 5         # ffmpeg start-up (about 1 s measured)
FRAME_STALE_S = 3
ATTACH_S = 10             # the page must open the stream this soon after the start
WRITE_TIMEOUT_S = 5
CUSTODY_POLL_S = 0.5
PRIVACY_POLL_S = 5       # control's own look at the gate; the helper polls it every 0.5 s and ends itself
PRIVACY_TIMEOUT_S = 5
FEED_PERIOD_S = 1
FRAME_MAX = 512 * 1024
LINE_MAX = 256
HELPER_BOUNDARY = b'lumenosview'
STREAM_BOUNDARY = 'lumenosframe'
HELPER_ERRORS = {'privacy_camera_blocked': 'privacy_camera_blocked', 'camera_unavailable': 'camera_unavailable',
                 'forbidden': 'camera_unavailable'}


class Malformed(Exception):
    """The helper's bytes are not the stream this module accepts."""


async def connect_helper(path=SOCKET, *, peer_uid=0):
    """The camera helper socket (systemd Accept=yes; the listener, and so the peer, is root).
    Nothing is ever sent on it and it is never half-closed: closing it is how a view stops."""
    reader, writer = await asyncio.open_unix_connection(path, limit=65536)
    try:
        peer = writer.get_extra_info('socket').getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        if struct.unpack('3i', peer)[1] != peer_uid:
            raise OSError('camera_peer_refused')
    except BaseException:
        writer.transport.abort()
        raise
    return reader, writer


def helper_reply(raw):
    """The helper's one line: None for {"ok":true}, else the refusal code for the owner. No line
    at all (systemd refused a second connection, or the helper died) is camera_unavailable."""
    try:
        if not (raw.endswith(b'\n') and len(raw) <= LINE_MAX):
            raise ValueError
        value = json.loads(raw)
        if isinstance(value, dict) and set(value) == {'ok'} and value['ok'] is True:
            return None
        if isinstance(value, dict) and value.get('ok') is False:
            return HELPER_ERRORS.get(value.get('error') if isinstance(value.get('error'), str) else '', 'camera_unavailable')
    except (ValueError, UnicodeError, RecursionError):
        pass
    return 'camera_unavailable'


async def read_part(reader):
    """One part of ffmpeg's mpjpeg output -> the JPEG bytes. Strict: the boundary line, exactly
    the two headers (names in any case), a bounded length, the JPEG start marker."""
    line = await reader.readline()
    for _ in range(2):  # the CRLF that closes the previous part
        if line not in (b'\r\n', b'\n'):
            break
        line = await reader.readline()
    if line.rstrip(b'\r\n') != b'--' + HELPER_BOUNDARY or not line.endswith(b'\n'):
        raise Malformed('boundary')
    headers = {}
    while True:
        line = await reader.readline()
        if not line.endswith(b'\n') or len(line) > LINE_MAX:
            raise Malformed('header')
        line = line.rstrip(b'\r\n')
        if not line:
            break
        name, colon, value = line.partition(b':')
        name = name.strip().lower()
        if not colon or name in headers or name not in (b'content-type', b'content-length'):
            raise Malformed('header')
        headers[name] = value.strip()
    length = headers.get(b'content-length', b'')
    if headers.get(b'content-type') != b'image/jpeg' or not (length.isdigit() and len(length) <= 7):
        raise Malformed('header')
    size = int(length)
    if not 4 <= size <= FRAME_MAX:
        raise Malformed('size')
    data = await reader.readexactly(size)
    if data[:2] != b'\xff\xd8':
        raise Malformed('jpeg')
    return data


def install(app, control, *, web, need, Refused, same_origin, cookie, hashed, validate, awake, confirm_card, card_visible,
            headers=None, connect=None, privacy=None, privacy_client=None, feed_path=FEED_PATH, trust_root=Path('/'), boot_id=None):
    """awake / confirm_card / card_visible: the same display receipt functions the apps routes get.
    connect() -> (reader, writer) of the helper. privacy_client: the root privacy helper's client
    (privacy_routes.Client); the gate /etc/lumenos/privacy is root-only, so this unprivileged
    process asks the helper's status and never reads it. privacy() -> awaitable bool replaces
    that question in tests. headers: what the response middleware adds, needed here because a
    stream's headers go out before it runs."""
    connect = connect or connect_helper

    async def camera_allowed():
        """Fail closed: no answer, a late answer or an odd answer is a block."""
        try:
            if privacy is not None:
                return await asyncio.wait_for(privacy(), PRIVACY_TIMEOUT_S) is True
            value = await asyncio.wait_for(privacy_client.request({'op': 'status'}), PRIVACY_TIMEOUT_S)
            return type(value) is dict and type(value.get('camera')) is dict and value['camera'].get('allowed') is True
        except Exception:
            return False
    # seq: one counter for the life of the process, so the feed never repeats or goes back
    # within this generation from one view to the next (the dimmer refuses that as a replay).
    state = {'view': None, 'last': None, 'seq': 0, 'feed_failed': False}
    key = (PUBLISHER, CARD_ID)
    output = FEED.AtomicFeed(feed_path, trust_root=trust_root, generation=control.generation)
    if boot_id is None:
        try:
            boot_id = Path('/proc/sys/kernel/random/boot_id').read_text().strip().lower()
        except OSError:
            boot_id = None

    def audit(event, subject=''):
        with control.tokens.db:
            control.tokens.audit(control.utc(), event, subject)

    # ---- the sign ----
    def show_card():
        """Publish the sign through the display core's rules (one foreground card; the cards it
        retires are audited as display.retire). The message is never changed afterwards: the
        kiosk page refuses a frame whose message changed under an unchanged revision, and its
        ttl_s bounds the time left from the first moment."""
        value = validate({'schema': 1, 'id': CARD_ID, 'type': 'text', 'placement': 'card', 'ttl_s': CARD_TTL_S, 'replace': True,
                          'dismissible': False, 'title': TITLE, 'source': 'Mirror', 'content': {'body': BODY}})
        control.expire()
        before, revisions, seq, stage = dict(control.messages), dict(control.revisions), control.seq, getattr(control, 'app_stage', None)
        control.app_stage = None  # a new foreground card retires whatever was staged
        control.messages = {k: r for k, r in control.messages.items() if r['message']['placement'] == 'toast' and k != key}
        revision = control.revisions.get(key, 0) + 1
        control.revisions[key] = revision
        control.messages[key] = {'publisher': PUBLISHER, 'revision': revision, 'expires': control.clock() + value['ttl_s'], 'message': value}
        control.seq += 1
        try:
            now = control.utc()
            with control.tokens.db:
                for retired in before.keys() - control.messages.keys():
                    control.tokens.audit(now, 'display.retire', retired[0] + '/' + retired[1])
                control.tokens.audit(now, 'display.show', PUBLISHER)
        except Exception:
            control.messages, control.revisions, control.seq, control.app_stage = before, revisions, seq, stage
            raise
        return revision

    def clear_card(revision, linger):
        """Take down exactly this view's sign. Once the helper has opened the camera the sign stays a few
        seconds more (only its expiry moves, and only earlier), so it is still on the screen
        while the helper stops ffmpeg."""
        row = control.messages.get(key)
        if row is None or row['revision'] != revision:
            return
        if linger:
            row['expires'] = min(row['expires'], control.clock() + CARD_LINGER_S)
        else:
            del control.messages[key]
        control.seq += 1

    # ---- the wake feed ----
    def feed_write():
        try:
            state['seq'] += 1
            output.write({'schema': 1, 'boot_id': boot_id, 'generation': control.generation, 'seq': state['seq'],
                          'mono_ms': math.floor(control.clock() * 1000), 'valid_for_ms': FEED.MAX_AGE_MS, 'view': True})
            state['feed_failed'] = False
        except Exception as error:
            if not state['feed_failed']:
                print('lumenos-control: camera view wake feed unavailable: ' + FEED.failure_reason(error), flush=True)
            state['feed_failed'] = True

    async def feed_loop(view):
        while not view['ended']:
            await asyncio.sleep(FEED_PERIOD_S)
            if not view['ended']:
                feed_write()

    # ---- custody ----
    def lost(view):
        """Why this view may not go on, or None. Synchronous: it is also the check made
        immediately before every frame is written."""
        if view['ended']:
            return view['reason']
        control.expire()
        row = control.messages.get(key)
        if row is None or row['revision'] != view['revision']:
            return 'camera_sign_not_visible'
        if not awake():
            return 'display_asleep'
        if not card_visible(PUBLISHER, CARD_ID, view['revision']):
            return 'camera_sign_not_visible'
        if control.sessions.get(view['session']) is not view['owner']:
            return 'session_ended'
        if view['started'] is None:
            return None
        now = control.clock()
        if now - view['started'] >= MAX_S:
            return 'max_time'
        if now >= view['lease']:
            return 'lease_lapsed'
        if view['reading'].done():
            return 'camera_unavailable'
        if view['frame_at'] is None and now - view['started'] > FIRST_FRAME_S:
            return 'camera_unavailable'
        if view['frame_at'] is not None and now - view['frame_at'] > FRAME_STALE_S:
            return 'camera_unavailable'
        request = view['stream']
        if request is None:
            return 'stream_not_attached' if now - view['started'] > ATTACH_S else None
        if request.transport is None or request.transport.is_closing():
            return 'stream_disconnected'
        return None

    def check(view):
        try:
            return lost(view)
        except Exception:
            return 'camera_unavailable'

    def end(view, reason):
        """Idempotent and synchronous: helper socket, sign, wake feed, audit. Each step runs
        whatever the one before it did."""
        if view['ended']:
            return
        view['ended'], view['reason'] = True, reason
        try:
            if view['writer'] is not None:
                view['writer'].transport.abort()
        except Exception:
            pass
        try:
            current = asyncio.current_task()
        except RuntimeError:
            current = None
        for task in view['tasks']:
            if task is not current:
                task.cancel()
        view['frame'] = None
        try:
            if view['revision'] is not None:
                clear_card(view['revision'], view['camera'])
        except Exception:
            pass
        output.clear()
        if state['view'] is view:
            state['view'] = None
            state['last'] = {'id': view['id'], 'owner': view['owner'], 'reason': reason}
        view['changed'].set()
        try:
            audit('camera.view.end', reason)
        except Exception:
            pass

    async def read_frames(view, reader):
        reason = 'camera_unavailable'
        try:
            while True:
                frame = await read_part(reader)
                view['frame'], view['frame_at'] = frame, control.clock()
                view['frames'] += 1
                view['changed'].set()
        except asyncio.CancelledError:
            reason = 'shutdown'
            raise
        except Exception:  # helper exit, a malformed or oversize part
            pass
        finally:
            end(view, reason)

    async def custody(view):
        reason = 'shutdown'
        try:
            while True:
                await asyncio.sleep(CUSTODY_POLL_S)
                reason = check(view)
                if reason:
                    return
                reason = 'shutdown'
        finally:
            end(view, reason)

    async def privacy_watch(view):
        """The second look at the camera gate. The helper is the first: it polls the gate itself
        every 0.5 s and ends, which read_frames sees as the end of its stream."""
        while not view['ended']:
            await asyncio.sleep(PRIVACY_POLL_S)
            if not view['ended'] and not await camera_allowed():
                end(view, 'privacy_camera_blocked')

    # ---- routes ----
    def gone(request, row):
        last = state['last']
        known = (last is not None and secrets.compare_digest(hashed(request.match_info['view']), hashed(last['id']))
                 and row is last['owner'])
        return web.json_response({'error': 'camera_view_gone', **({'reason': last['reason']} if known else {})}, status=404)

    def find(request, row):
        """The held view, only for the owner session that started it."""
        view = state['view']
        if (view is None or view['started'] is None or view['ended'] or row is not view['owner']
                or not secrets.compare_digest(hashed(request.match_info['view']), hashed(view['id']))):
            return None
        return view

    def refuse(view):
        reason = check(view)
        if reason == 'session_ended':
            raise Refused(401, 'owner_session_expired')
        need(reason is None, 409, reason if reason in ('privacy_camera_blocked', 'camera_sign_not_visible', 'display_asleep') else 'camera_unavailable')

    async def start(request):
        owner = await control.owner(request, True)
        session = hashed(request.cookies.get(cookie, ''))
        control.rate('camera-view', 6, 60)
        need(state['view'] is None, 409, 'camera_view_busy')
        need(await camera_allowed(), 409, 'privacy_camera_blocked')
        need(control.sessions.get(session) is owner, 401, 'owner_session_expired')
        need(state['view'] is None, 409, 'camera_view_busy')  # nothing awaits from here until the view is the one view
        audit('camera.view.start')
        view = {'id': secrets.token_hex(16), 'session': session, 'owner': owner, 'revision': None,
                'started': None, 'camera': False, 'lease': None, 'writer': None, 'reading': None, 'tasks': [], 'frame': None, 'frame_at': None,
                'frames': 0, 'stream': None, 'ended': False, 'reason': None, 'changed': asyncio.Event()}
        state['view'] = view
        try:
            # The wake feed first: the dimmer lights the screen from it, and the display's
            # known-awake record can follow two seconds or more behind.
            feed_write()
            view['tasks'].append(asyncio.create_task(feed_loop(view)))
            view['revision'] = show_card()
            # The sign must be on the screen, confirmed by the renderer, before the camera is touched.
            seen = await confirm_card(PUBLISHER, CARD_ID, view['revision'], CARD_WAIT_S)
            need(not view['ended'], 409, 'camera_unavailable')
            need(seen, 409, 'camera_sign_not_visible' if awake() else 'display_asleep')
            refuse(view)
            try:
                reader, view['writer'] = await asyncio.wait_for(connect(), CONNECT_TIMEOUT_S)
                error = helper_reply(await asyncio.wait_for(reader.readline(), CONNECT_TIMEOUT_S))
            except (OSError, asyncio.TimeoutError, ValueError):
                raise Refused(409, 'camera_unavailable') from None
            need(error is None, 409, error)
            view['camera'] = True  # the helper has the camera open from here: the sign lingers past the end
            # The helper was awaited: the same conditions again, as the last step before the view is held.
            refuse(view)
            view['started'] = control.clock()
            view['lease'] = view['started'] + LEASE_S
            view['reading'] = asyncio.create_task(read_frames(view, reader))
            view['tasks'] += [view['reading'], asyncio.create_task(custody(view)), asyncio.create_task(privacy_watch(view))]
        except Refused as exc:
            end(view, exc.code)
            raise
        except BaseException:
            end(view, 'camera_unavailable')
            raise
        return web.json_response({'view': view['id'], 'lease_s': LEASE_S, 'max_s': MAX_S})

    async def renew(request):
        row = await control.owner(request, True)
        view = find(request, row)
        if view is not None:
            reason = check(view)
            if reason is None:
                view['lease'] = control.clock() + LEASE_S
                return web.json_response({'lease_s': LEASE_S})
            end(view, reason)
        return gone(request, row)

    async def stop(request):
        # Only reduces authority: a live cookie plus Origin/CSRF is enough (no PAM dependency).
        row = control.local_owner(request, True)
        view = find(request, row)
        if view is None:
            return gone(request, row)
        end(view, 'stopped')
        return web.json_response({'stopped': True})

    async def stream(request):
        need(request.method == 'GET', 405, 'http_refused')
        same_origin(request)
        row = await control.owner(request)
        view = find(request, row)
        if view is None:
            return gone(request, row)
        need(view['stream'] is None, 409, 'camera_view_busy')
        view['stream'] = request  # one consumer, once: when it goes, the view ends
        response = web.StreamResponse(headers={**(headers or {}), 'Content-Type': 'multipart/x-mixed-replace; boundary=' + STREAM_BOUNDARY,
                                               'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})
        response.force_close()
        reason = 'stream_disconnected'
        try:
            await response.prepare(request)
            sent = 0
            while True:
                while not view['ended'] and view['frames'] == sent:
                    view['changed'].clear()
                    await view['changed'].wait()
                # Nothing awaits between this check and the write of the frame it allows.
                lost_now = check(view)
                if lost_now:
                    reason = lost_now
                    break
                sent, frame = view['frames'], view['frame']  # the latest only: a slow client skips frames
                part = ('--%s\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n' % (STREAM_BOUNDARY, len(frame))).encode() + frame + b'\r\n'
                try:
                    await asyncio.wait_for(response.write(part), WRITE_TIMEOUT_S)
                except asyncio.TimeoutError:
                    reason = 'stream_stalled'
                    break
        except asyncio.CancelledError:
            raise
        except Exception:  # the client went away
            pass
        finally:
            end(view, reason)
        if response.prepared:
            try:
                await asyncio.wait_for(response.write_eof(), 1)
            except Exception:
                pass
            return response
        raise Refused(409, 'camera_unavailable')

    async def shutdown(_app):
        if state['view'] is not None:
            end(state['view'], 'shutdown')

    app.on_shutdown.append(shutdown)
    app.router.add_post('/owner/camera/view', start)
    app.router.add_get('/owner/camera/view/{view}/stream', stream)
    app.router.add_post('/owner/camera/view/{view}/renew', renew)
    app.router.add_post('/owner/camera/view/{view}/stop', stop)
    control.camera_view = {'state': state, 'end': end}  # the one view of this daemon (tests and shutdown reach it here)
    return control.camera_view
