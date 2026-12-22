"""Owner-cookie adapter for fixed UI update jobs. Never executes the updater as the web user."""
import asyncio
import json
import socket
import struct

class Client:
 def __init__(self,path='/run/lumenos-control-updates.sock'):self.path=path
 def _call(self,op):
  with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)as conn:
   conn.settimeout(30);conn.connect(self.path)
   if struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]!=0:raise ValueError('update_peer_refused')
   conn.sendall((json.dumps({'op':op})+'\n').encode());raw=b''
   while b'\n'not in raw and len(raw)<=65536:
    chunk=conn.recv(65537-len(raw))
    if not chunk:break
    raw+=chunk
   if not raw.endswith(b'\n')or raw.count(b'\n')!=1 or len(raw)>65536:raise ValueError('update_reply_invalid')
   reply=json.loads(raw)
   if reply.get('ok')is not True:raise ValueError(reply.get('error','update_unavailable'))
   if set(reply)!={'ok','result'}or not isinstance(reply['result'],dict):raise ValueError('update_reply_invalid')
   return reply['result']
 async def request(self,op):return await asyncio.to_thread(self._call,op)
def install(app,control,*,web,need,Refused,body,same_origin,client=None):
 client=client or Client()
 async def call(op):
  try:return await client.request(op)
  except ValueError as exc:
   code=str(exc);code=code if code.startswith('update_')and len(code)<80 else 'update_unavailable'
   raise Refused(409 if code in ('update_busy','update_not_available')else 429 if code=='update_rate_limited'else 503,code)from None
  except (OSError,TimeoutError):raise Refused(503,'update_unavailable')from None
 async def read(request):
  same_origin(request);await control.owner(request);return web.json_response(await call('status'))
 async def change(request):
  await control.owner(request,True);value=await body(request);need(isinstance(value,dict)and not value,400,'update_fields_invalid');control.rate('update-requests',6,60)
  op='check'if request.path.endswith('check-now')else 'install'
  with control.tokens.db:control.tokens.audit(control.utc(),'ui-update.requested',op)
  try:result=await call(op)
  except Refused:
   with control.tokens.db:control.tokens.audit(control.utc(),'ui-update.refused',op)
   raise
  return web.json_response(result,status=202)
 app.router.add_get('/owner/updates',read)
 app.router.add_post('/owner/updates/check-now',change);app.router.add_post('/owner/updates/install-now',change)
