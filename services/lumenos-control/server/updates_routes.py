"""Owner-cookie adapter for fixed UI and OS update jobs. Never executes an updater as the web user.

Each route maps to one fixed operation. Owner settings carry bounded public trust/source
data, never a command, unit, filesystem path or private signing key. Installs and settings
changes require password re-entry. Root decides admission and validates settings.
"""
import asyncio
import json
import socket
import struct

class Client:
 def __init__(self,path='/run/lumenos-control-updates.sock'):self.path=path
 def _call(self,op,value=None):
  payload=(json.dumps({**(value or {}),'op':op})+'\n').encode()
  if len(payload)>(32768 if op in ('settings','settings-automatic','settings-developer')else 1024):raise ValueError('update_settings_invalid')
  with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)as conn:
   conn.settimeout(30);conn.connect(self.path)
   if struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]!=0:raise ValueError('update_peer_refused')
   conn.sendall(payload);raw=b''
   while b'\n'not in raw and len(raw)<=65536:
    chunk=conn.recv(65537-len(raw))
    if not chunk:break
    raw+=chunk
   if not raw.endswith(b'\n')or raw.count(b'\n')!=1 or len(raw)>65536:raise ValueError('update_reply_invalid')
   reply=json.loads(raw)
   if reply.get('ok')is not True:raise ValueError(reply.get('error','update_unavailable'))
   if set(reply)!={'ok','result'}or not isinstance(reply['result'],dict):raise ValueError('update_reply_invalid')
   return reply['result']
 async def request(self,op,value=None):return await asyncio.to_thread(self._call,op,value)
def install(app,control,*,web,need,Refused,body,same_origin,cookie,hashed,client=None,diagnostic=None,invalidate=lambda:None):
 client=client or Client()
 async def call(op,value=None):
  try:return await client.request(op)if value is None else await client.request(op,value)
  except ValueError as exc:
   code=str(exc);code=code if code.startswith('update_')and len(code)<80 else 'update_unavailable'
   raise Refused(409 if code in ('update_busy','update_not_available','update_layout_not_admitted','update_settings_conflict')else 429 if code=='update_rate_limited'else 422 if code in ('update_settings_invalid','update_developer_manual_only')else 503,code)from None
  except (OSError,TimeoutError):raise Refused(503,'update_unavailable')from None
 async def read(request):
  same_origin(request);await control.owner(request)
  # Progress stays live: coalesce concurrent reads, but do not reuse a completed status.
  result=await call('status')if diagnostic is None else await diagnostic(client,'status',lambda:call('status'),False)
  return web.json_response(result)
 ROUTES={'/owner/updates/check-now':'check','/owner/updates/install-now':'install','/owner/updates/os/check-now':'os-check','/owner/updates/os/install-now':'os-install'}
 async def change(request):
  op=ROUTES[request.path];owner=await control.owner(request,True);value=await body(request);need(isinstance(value,dict),400,'update_fields_invalid')
  if op.endswith('install'):
   # Install changes what the Mirror runs (an OS install also restarts it): password re-entry.
   need(set(value)<={'password'},400,'update_fields_invalid');need('password'in value,401,'update_password_required')
   epoch=await control.password(value['password'],peer=request.remote or 'unknown',priority=owner.get('auth_ticket'),owner=True)
   need(epoch==owner['epoch']and control.sessions.get(hashed(request.cookies.get(cookie,'')))is owner,401,'owner_session_expired')
  else:need(not value,400,'update_fields_invalid')
  control.rate('update-requests',6,60);subject='os-update'if op.startswith('os-')else 'ui-update'
  with control.tokens.db:control.tokens.audit(control.utc(),subject+'.requested',op)
  invalidate()
  try:result=await call(op)
  except Refused:
   with control.tokens.db:control.tokens.audit(control.utc(),subject+'.refused',op)
   raise
  finally:invalidate()
  return web.json_response(result,status=202)
 async def read_no_store(request):
  response=await read(request);response.headers['Cache-Control']='no-store';return response
 async def settings_read(request):
  same_origin(request);await control.owner(request)
  response=web.json_response(await call('settings'));response.headers['Cache-Control']='no-store';return response
 async def settings_change(request):
  same_origin(request);owner=await control.owner(request,True);value=await body(request)
  op='settings-automatic'if request.path.endswith('/automatic')else 'settings-developer'
  fields={'password','expected_revision','components'}|({'enabled'}if op=='settings-developer'else set())
  need(isinstance(value,dict)and set(value)==fields,400,'update_fields_invalid')
  epoch=await control.password(value['password'],peer=request.remote or 'unknown',priority=owner.get('auth_ticket'),owner=True)
  need(epoch==owner['epoch']and control.sessions.get(hashed(request.cookies.get(cookie,'')))is owner,401,'owner_session_expired')
  control.rate('update-requests',6,60)
  with control.tokens.db:control.tokens.audit(control.utc(),'updates.settings.requested',op)
  invalidate()
  try:result=await call(op,{k:v for k,v in value.items()if k!='password'})
  finally:invalidate()
  response=web.json_response(result);response.headers['Cache-Control']='no-store';return response
 app.router.add_get('/owner/updates/settings',settings_read)
 app.router.add_post('/owner/updates/automatic',settings_change)
 app.router.add_post('/owner/updates/developer',settings_change)
 app.router.add_get('/owner/updates',read_no_store)
 for path in ROUTES:app.router.add_post(path,change)
