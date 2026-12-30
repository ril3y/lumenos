"""Owner SSH-key routes: list, add and remove the keys that can log in as `mirror`.

Every change needs the owner's session AND the Mirror password typed again: an SSH key is a
login. The key is checked here and again by the helper, which runs as `mirror` and is the only
code that writes the file. The audit log gets each change's fingerprint, never the key.
"""
import asyncio
import importlib.util
import json
from pathlib import Path
import socket
import struct
import time

spec = importlib.util.spec_from_file_location('ssh_route_policy', Path(__file__).with_name('ssh_policy.py'))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

SOCKET = '/run/lumenos-control-ssh.sock'
MAX_REPLY = 64 * 1024
STATUS = {
    'ssh_fields_invalid': 400, 'ssh_key_invalid': 400, 'ssh_key_type_refused': 400,
    'ssh_key_options_refused': 400, 'ssh_key_comment_invalid': 400, 'ssh_key_too_weak': 400,
    'ssh_key_not_found': 404, 'ssh_key_exists': 409, 'ssh_key_limit': 409, 'ssh_keys_full': 409,
    'ssh_last_key': 409,
}


class Client:
    def __init__(self, path=SOCKET):
        self.path = path

    def _request(self, value):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            deadline = time.monotonic() + 28
            c.settimeout(5)
            c.connect(self.path)
            uid = struct.unpack('3i', c.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
            P.require(uid == 0, 'ssh_peer_refused')
            c.sendall((json.dumps(value) + '\n').encode())
            raw = b''
            while b'\n' not in raw and len(raw) <= MAX_REPLY:
                left = deadline - time.monotonic()
                P.require(left > 0, 'ssh_unavailable')
                c.settimeout(left)
                chunk = c.recv(MAX_REPLY + 1 - len(raw))
                if not chunk:
                    break
                raw += chunk
        P.require(raw.endswith(b'\n') and raw.count(b'\n') == 1, 'ssh_reply_invalid')
        try:
            reply = json.loads(raw)
        except ValueError:
            raise P.SshError('ssh_reply_invalid') from None
        P.require(type(reply) is dict and type(reply.get('ok')) is bool, 'ssh_reply_invalid')
        if not reply['ok']:
            code = reply.get('error')
            ok = type(code) is str and code.startswith('ssh_') and len(code) < 80
            raise P.SshError(code if ok else 'ssh_unavailable')
        P.require(set(reply) == {'ok', 'ssh'} and type(reply['ssh']) is dict, 'ssh_reply_invalid')
        return reply['ssh']

    async def request(self, value):
        return await asyncio.to_thread(self._request, value)


def install(app, control, *, web, need, Refused, body, same_origin, cookie, hashed, client=None):
    client = client or Client()

    async def call(value):
        try:
            return await client.request(value)
        except P.SshError as error:
            code = str(error)
            raise Refused(STATUS.get(code, 503), code) from None
        except (OSError, TimeoutError):
            raise Refused(503, 'ssh_unavailable') from None

    async def reauthenticate(request, value):
        """The owner session, confirmed by the password typed again for this change."""
        owner = await control.owner(request, True)
        need('password' in value, 401, 'ssh_password_required')
        epoch = await control.password(value['password'], peer=request.remote or 'unknown',
                                       priority=owner.get('auth_ticket'), owner=True)
        current = control.sessions.get(hashed(request.cookies.get(cookie, '')))
        need(epoch == owner['epoch'] and current is owner, 401, 'owner_session_expired')

    def audit(event, subject):
        try:
            with control.tokens.db:
                control.tokens.audit(control.utc(), event, subject)
            return True
        except Exception:
            return False

    async def change(op, subject, request_value):
        control.rate('ssh-changes', 12, 60)
        need(audit('ssh.requested', subject), 503, 'ssh_audit_unavailable')
        try:
            result = await call(request_value)
        except Refused:
            audit('ssh.failed', subject)
            raise
        # The helper has already made the change: report it as made, and say the record is missing,
        # instead of claiming nothing changed.
        if not audit('ssh.changed', subject):
            result = {**result, 'audit_recorded': False}
        return web.json_response(result, headers={'Cache-Control': 'no-store'})

    async def read(request):
        same_origin(request)
        await control.owner(request)
        return web.json_response(await call({'op': 'status'}), headers={'Cache-Control': 'no-store'})

    async def add(request):
        control.local_owner(request, True)
        value = await body(request)
        need(type(value) is dict and set(value) == {'key', 'password'}, 400, 'ssh_fields_invalid')
        need(type(value['key']) is str and len(value['key']) <= P.MAX_LINE, 400, 'ssh_fields_invalid')
        try:
            key = P.parse_key(value['key'])
        except P.SshError as error:
            raise Refused(STATUS.get(str(error), 400), str(error)) from None
        await reauthenticate(request, value)
        return await change('add', 'ssh:add:' + key['fingerprint'], {'op': 'add', 'key': key['line']})

    async def remove(request):
        control.local_owner(request, True)
        value = await body(request)
        need(type(value) is dict and set(value) - {'confirm_last'} == {'fingerprint', 'password'},
             400, 'ssh_fields_invalid')
        confirm_last = value.get('confirm_last', False)
        fingerprint = value['fingerprint']
        need(type(confirm_last) is bool and type(fingerprint) is str and P.FINGERPRINT.fullmatch(fingerprint),
             400, 'ssh_fields_invalid')
        await reauthenticate(request, value)
        return await change('remove', 'ssh:remove:' + fingerprint,
                            {'op': 'remove', 'fingerprint': fingerprint, 'confirm_last': confirm_last})

    app.router.add_get('/owner/ssh', read)
    app.router.add_post('/owner/ssh/keys', add)
    app.router.add_post('/owner/ssh/keys/remove', remove)
