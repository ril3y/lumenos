"""Owner Voice ("Hey Lumen") page routes. Owner cookie only; agent keys never reach them.

Config, token credential and network drop-in go through the fixed root voice helper
(/run/lumenos-control-voice.sock, voice-helper.py). Start/stop goes through the existing
registered service-control helper for the one registered "wakeword" service: no generic
widening, no unit names from the network. Status never carries a transcript or the token.
"""
import asyncio
import importlib.util
import json
from pathlib import Path
import socket
import struct
import time


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


V = _load('voice_route_policy', 'voice_policy.py')
SR = _load('voice_route_services', 'service_routes.py')
ERRORS = (V.ServiceError, SR.P.ServiceError)
SERVICE_ID = 'wakeword'
FIELD_ERRORS = {'voice_fields_invalid', 'voice_threshold_invalid', 'voice_timing_invalid', 'voice_bridge_invalid', 'voice_bridge_required',
                'voice_bridge_ip_required', 'voice_bridge_plaintext_lan_only', 'voice_token_invalid'}
CONFLICTS = {'voice_microphone_blocked', 'service_conflict', 'service_is_off', 'service_mode_unconfirmed', 'service_start_unconfirmed',
             'service_runtime_check_failed', 'service_stop_unconfirmed', 'service_registry_changed', 'service_not_configured', 'service_privacy_blocked'}


class Client:
    """The root voice helper: one JSON line each way, root peer only."""
    def __init__(self, path='/run/lumenos-control-voice.sock'):
        self.path = path

    def _request(self, value):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            deadline = time.monotonic() + 55
            conn.settimeout(5)
            conn.connect(self.path)
            V.require(struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] == 0, 'voice_peer_refused')
            conn.sendall((json.dumps(value) + '\n').encode())
            raw = b''
            while b'\n' not in raw and len(raw) <= 16384:
                left = deadline - time.monotonic()
                V.require(left > 0, 'voice_unavailable')
                conn.settimeout(left)
                chunk = conn.recv(16385 - len(raw))
                if not chunk:
                    break
                raw += chunk
            V.require(raw.endswith(b'\n') and raw.count(b'\n') == 1, 'voice_reply_invalid')
            reply = V.S.parse(raw, 16384)
            V.require(type(reply) is dict and type(reply.get('ok')) is bool, 'voice_reply_invalid')
            if not reply['ok']:
                code = reply.get('error')
                raise V.ServiceError(code if type(code) is str and code.startswith(('voice_', 'service_', 'privacy_')) and len(code) < 80 else 'voice_unavailable')
            V.require(set(reply) == {'ok', 'voice'} and type(reply['voice']) is dict, 'voice_reply_invalid')
            return reply['voice']

    async def request(self, value):
        return await asyncio.to_thread(self._request, value)


def state_of(service, store, indicator):
    """armed / starting / error / off from the unit, the config and the held indicator lease."""
    active, mode = service.get('active', 'unknown'), service.get('mode', 'unknown')
    if mode=='off'and active in ('inactive','failed')and not service.get('inconsistent')and not service.get('error'):
        return 'off'  # a failed last attempt does not mean a disabled, stopped unit is still on
    if (active == 'failed' or service.get('sub') == 'auto-restart' or service.get('runtime_check')
        or service.get('result') not in (None, '', 'unknown', 'success') or service.get('inconsistent')
        or mode == 'off' and active not in ('inactive','failed') or store.get('config_error') or service.get('error')):
        return 'error'
    if active in ('active', 'activating', 'reloading'):
        if store.get('microphone_allowed')is not True or indicator.get('display_awake')is not True:return 'paused'
        if (indicator.get('display_owner') or {}).get('phase') in ('reconciling', 'retiring', 'restoring', 'quarantined'):
            return 'paused'
        return 'armed' if store.get('microphone_allowed') is True and indicator.get('capture_authorized') is True else 'starting'
    return 'off' if mode in ('off', 'manual', 'automatic') else 'error'


def install(app, control, *, web, need, Refused, body, same_origin, cookie, hashed, indicator, client=None, service_client=None):
    client = client or Client()
    services = service_client or SR.Client()
    diagnostics=SR.diagnostic_cache(control)

    def refused(exc):
        code = str(exc)
        status = 400 if code in FIELD_ERRORS else 409 if code in CONFLICTS else 422 if code == 'voice_config_invalid' else 429 if code == 'service_rate_limited' else 503
        return Refused(status, code)

    async def voice(value):
        try:
            return await client.request(value)
        except ERRORS as exc:
            raise refused(exc) from None
        except (OSError, TimeoutError):
            raise Refused(503, 'voice_unavailable') from None

    async def service(value):
        try:
            return await services.request(value)
        except ERRORS as exc:
            raise refused(exc) from None
        except (OSError, TimeoutError):
            raise Refused(503, 'service_unavailable') from None

    async def pin():
        try:
            rows = await asyncio.to_thread(services.entries)
        except (*ERRORS, OSError):
            raise Refused(503, 'service_registry_unavailable') from None
        need(SERVICE_ID in rows, 503, 'voice_service_unavailable')
        return SR.P.policy_pin(rows[SERVICE_ID])

    async def compose(*,diagnostic=False,passive=False):
        async def checked(target,value,run):
            if not diagnostic:return await run()
            result,_=await diagnostics.read(SR.diagnostic_key(target,value),run,passive)
            return result
        store,unit = await asyncio.gather(checked(client,{'op':'status'},lambda:voice({'op':'status'})),checked(services,{'op':'status','id':SERVICE_ID},lambda:service({'op':'status','id':SERVICE_ID})),return_exceptions=True)
        if isinstance(store,BaseException):raise store
        if isinstance(unit,Refused):unit={'mode':'unknown','active':'unknown','error':unit.code}
        elif isinstance(unit,BaseException):raise unit
        live = indicator.status()
        settings = store.get('settings') or {k: v for k, v in V.DEFAULTS.items()}
        return {'enabled': unit.get('mode') == 'automatic', 'state': state_of(unit, store, live),
                'service': {k: unit.get(k) for k in ('mode', 'active', 'sub', 'since', 'exit_code', 'restarts', 'error', 'result') if k in unit},
                'runtime_check': unit.get('runtime_check'), 'display_awake':live['display_awake'],
                'pause_reason':('microphone_blocked'if store.get('microphone_allowed')is not True else 'display_not_known_awake'if live['display_awake']is not True else 'native_display_unconfirmed')if state_of(unit,store,live)=='paused'else None,
                'display_owner':live.get('display_owner'),
                'microphone_allowed': store.get('microphone_allowed') is True, 'configured': store.get('configured') is True,
                'config_error': store.get('config_error'), 'token_set': store.get('token_set') is True, 'settings': settings,
                'defaults': V.DEFAULTS, 'limits': {k: list(v) for k, v in V.LIMITS.items()},
                'last_wake_utc': live['last_wake_utc'], 'last_result': live['last_result'], 'renderer_ack_fresh': live['renderer_ack_fresh']}

    def audit(event, subject):
        with control.tokens.db:
            control.tokens.audit(control.utc(), event, subject)

    async def read(request):
        same_origin(request)
        await control.owner(request)
        return web.json_response(await compose(diagnostic=True,passive=request.headers.get('X-Lumenos-Passive')=='1'), headers={'Cache-Control': 'no-store'})

    async def enable(request):
        owner = await control.owner(request, True)
        value = await body(request)
        need(isinstance(value, dict) and {'password', 'settings'} <= set(value) <= {'password', 'settings', 'token', 'clear_token'}, 400, 'voice_fields_invalid')
        try:
            settings = V.fields(value['settings'])
            V.require(value.get('token') is None or V.token_ok(value['token']), 'voice_token_invalid')
            V.require(value.get('clear_token', False) in (True, False) and not (value.get('token') is not None and value.get('clear_token')), 'voice_fields_invalid')
        except V.ServiceError as exc:
            raise refused(exc) from None
        control.rate('voice-changes', 12, 60)
        epoch = await control.password(value['password'], peer=request.remote or 'unknown', priority=owner.get('auth_ticket'), owner=True)
        need(epoch == owner['epoch'] and control.sessions.get(hashed(request.cookies.get(cookie, ''))) is owner, 401, 'owner_session_expired')
        store = await voice({'op': 'status'})
        need(store.get('microphone_allowed') is True, 409, 'voice_microphone_blocked')
        policy = await pin()
        preflight = await service({'op':'status','id':SERVICE_ID})
        need(not preflight.get('runtime_check')or preflight['runtime_check'].get('reason')=='configuration-invalid',409,'service_runtime_check_failed')
        need(control.sessions.get(hashed(request.cookies.get(cookie, ''))) is owner, 401, 'owner_session_expired')
        # Durable intent before the privilege boundary; no password, token, URL or body is logged.
        subject = 'wakeword:enable@' + hashed(request.cookies.get(cookie, ''))[:16]
        audit('voice.requested', subject)
        try:
            request_value = {'op': 'configure', 'settings': settings}
            if value.get('token') is not None:
                request_value['token'] = value['token']
            if value.get('clear_token'):
                request_value['clear_token'] = True
            diagnostics.invalidate()
            await voice(request_value)
            unit = await service({'op': 'status', 'id': SERVICE_ID})
            need(control.sessions.get(hashed(request.cookies.get(cookie, ''))) is owner, 401, 'owner_session_expired')
            if unit.get('mode') in ('automatic','manual') and unit.get('active') in ('active', 'activating','reloading'):
                await service({'op': 'restart', 'id': SERVICE_ID, 'policy': policy})
            else:
                await service({'op': 'mode', 'id': SERVICE_ID, 'mode': 'automatic', 'policy': policy})
        except Refused:
            audit('voice.failed', subject)
            raise
        finally:diagnostics.invalidate()
        audit('voice.changed', subject)
        return web.json_response(await compose())

    async def disable(request):
        # Turning the microphone consumer off needs only the live cookie + Origin/CSRF (like Block).
        control.local_owner(request, True)
        value = await body(request)
        need(value == {}, 400, 'voice_fields_invalid')
        subject = 'wakeword:disable@' + hashed(request.cookies.get(cookie, ''))[:16]
        try:
            audit('voice.requested', subject)
        except Exception:
            pass
        diagnostics.invalidate()
        try:
            await service({'op': 'mode', 'id': SERVICE_ID, 'mode': 'off', 'policy': await pin()})
        except Refused:
            try:
                audit('voice.failed', subject)
            except Exception:
                pass
            raise
        finally:diagnostics.invalidate()
        try:
            audit('voice.changed', subject)
        except Exception:
            pass
        return web.json_response(await compose())

    app.router.add_get('/owner/voice', read)
    app.router.add_post('/owner/voice/enable', enable)
    app.router.add_post('/owner/voice/disable', disable)
