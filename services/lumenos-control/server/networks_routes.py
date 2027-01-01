"""Owner LAN policy. The helper only receives a single edit and a configuration digest."""
import asyncio
import hashlib
import importlib.util
import ipaddress
import json
from pathlib import Path
import re
import socket
import struct

spec = importlib.util.spec_from_file_location('network_edits', Path(__file__).with_name('networks_policy.py'))
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)
SOCKET = '/run/lumenos-control-networks.sock'
ERRORS = {'networks_home': 409, 'networks_mode': 409, 'networks_current': 409, 'networks_duplicate': 409, 'networks_missing': 409,
          'networks_limit': 409, 'networks_invalid': 400, 'networks_stale': 409}


async def dispatch(edit):
    async with asyncio.timeout(10):
        reader, writer = await asyncio.open_unix_connection(SOCKET, limit=1024)
        try:
            peer = writer.get_extra_info('socket').getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            if struct.unpack('3i', peer)[1] != 0:
                raise OSError('helper identity')
            writer.write(json.dumps(edit).encode() + b'\n')
            await writer.drain()
            raw = await reader.readuntil(b'\n')
            reply = json.loads(raw)
            if type(reply) is dict and reply.get('ok') is False and isinstance(reply.get('error'), str):
                raise ValueError(reply['error'])
            if type(reply) is not dict or set(reply) != {'ok'} or reply['ok'] is not True:
                raise OSError('helper response')
        finally:
            writer.close()


class Access:
    """Read the same trusted bytes on admission and after a save. Also evict existing streams."""
    def __init__(self, initial, reader, bind=None):
        self.last_good = tuple(initial)
        self.bind = ipaddress.ip_address(bind) if bind is not None else None
        self.reader = reader
        self.active = {}

    def snapshot(self):
        if self.reader is None:
            return self.last_good, None
        raw, nets = self.reader()
        if not nets:
            raise ValueError('networks_unavailable')
        self.last_good = tuple(nets)
        return self.last_good, hashlib.sha256(raw).hexdigest()

    def admission(self):
        # Editing always needs a fresh snapshot. Existing access survives read faults.
        try:
            return self.snapshot()[0]
        except Exception:
            return self.last_good

    def sweep(self):
        if not self.active:
            return
        networks = self.admission()
        if not networks:
            return
        for transport, peer in list(self.active.items()):
            if not any(peer in net for net in networks):
                transport.abort()

    async def watch(self, app):
        async def poll():
            while True:
                await asyncio.sleep(0.5)
                self.sweep()
        task = asyncio.create_task(poll())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def install(app, control, access, *, web, need, Refused, body, same_origin, cookie, hashed, send=None):
    send = send or dispatch
    if access.reader is not None:
        app.cleanup_ctx.append(access.watch)

    def current(request):
        peer = ipaddress.ip_address(request.transport.get_extra_info('peername')[0])
        try:
            nets, revision = access.snapshot()
        except Exception:
            raise Refused(503, 'networks_unavailable') from None
        need(revision is not None, 503, 'networks_unavailable')
        protected = [str(n) for n in nets if peer in n]
        need(protected, 403, 'lan_peer_required')
        home = [str(n) for n in nets if access.bind is not None and access.bind in n]
        return dict(networks=list(map(str, nets)), protected=protected, home=home,
                    revision=revision, peer=str(peer))

    async def read(request):
        same_origin(request)
        await control.owner(request)
        return web.json_response(current(request))

    def audit(event, subject):
        try:
            with control.tokens.db:
                control.tokens.audit(control.utc(), 'networks.' + event, subject)
            return True
        except Exception:
            return False

    async def change(request):
        control.local_owner(request, True)
        data = await body(request)
        need(type(data) is dict and set(data) == {'op', 'network', 'revision', 'password'}
             and data['op'] in ('add', 'remove') and isinstance(data['network'], str)
             and 0 < len(data['network']) <= 64 and isinstance(data['revision'], str)
             and re.fullmatch('[0-9a-f]{64}', data['revision']), 400, 'networks_invalid')
        before = current(request)
        need(before['revision'] == data['revision'], 409, 'networks_stale')
        try:
            expected = policy.plan(before['networks'], data['op'], data['network'], before['peer'], access.bind)
        except ValueError as exc:
            code = str(exc) if str(exc) in ERRORS else 'networks_invalid'
            raise Refused(ERRORS[code], code) from None
        control.rate('network-changes', 12, 60)
        owner = await control.owner(request, True)
        epoch = await control.password(data['password'], peer=before['peer'],
                                       priority=owner.get('auth_ticket'), owner=True)
        control.expire()
        need(epoch == owner['epoch'] and control.sessions.get(hashed(request.cookies.get(cookie, ''))) is owner,
             401, 'owner_session_expired')
        edit = dict(op=data['op'], network=data['network'], revision=data['revision'], peer=before['peer'])
        subject = edit['op'] + ':' + edit['network']
        need(audit('requested', subject), 503, 'networks_unavailable')
        try:
            await send(edit)
            # A confirmed removal must still restrict access if readback fails.
            # Never extend access without a fresh trusted read, or undo a newer list.
            if edit['op'] == 'remove' and list(map(str, access.last_good)) == before['networks']:
                access.last_good = tuple(policy.CONFIG.networks(expected))
        except Exception as exc:
            audit('unconfirmed', subject)
            code = str(exc) if isinstance(exc, ValueError) and str(exc) in ERRORS else 'networks_unavailable'
            raise Refused(ERRORS.get(code, 503), code) from None
        finally:
            access.sweep()
        try:
            result = current(request)
            need(result['networks'] == expected, 409, 'networks_stale')
        except Refused:
            audit('unconfirmed', subject)
            raise
        if not audit('changed', subject):
            result['audit_recorded'] = False
        return web.json_response(result)

    app.router.add_get('/owner/networks', read)
    app.router.add_post('/owner/networks', change)
