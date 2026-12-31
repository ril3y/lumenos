"""Owner-only privacy adapter; native helper independently enforces master policy."""
import asyncio,importlib.util,json,socket,struct,time
from pathlib import Path
s=importlib.util.spec_from_file_location('privacy_route_policy',Path(__file__).with_name('service_policy.py'));P=importlib.util.module_from_spec(s);s.loader.exec_module(P)
class Client:
 def __init__(self,path='/run/lumenos-control-privacy.sock'):self.path=path
 def _request(self,value):
  with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)as c:
   deadline=time.monotonic()+115;c.settimeout(5);c.connect(self.path);uid=struct.unpack('3i',c.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1];P.require(uid==0,'privacy_peer_refused');c.sendall((json.dumps(value)+'\n').encode());raw=b''
   while b'\n'not in raw and len(raw)<=131072:
    left=deadline-time.monotonic();P.require(left>0,'privacy_unavailable');c.settimeout(left);chunk=c.recv(131073-len(raw))
    if not chunk:break
    raw+=chunk
   P.require(raw.endswith(b'\n')and raw.count(b'\n')==1,'privacy_reply_invalid');r=P.parse(raw,131072);P.require(type(r)is dict and type(r.get('ok'))is bool,'privacy_reply_invalid')
   if not r['ok']:
    code=r.get('error');raise P.ServiceError(code if type(code)is str and code.startswith(('privacy_','service_'))and len(code)<80 else 'privacy_unavailable')
   P.require(set(r)=={'ok','privacy'}and type(r['privacy'])is dict,'privacy_reply_invalid');return r['privacy']
 async def request(self,value):return await asyncio.to_thread(self._request,value)
def install(app,control,*,web,need,Refused,body,same_origin,cookie,hashed,client=None,diagnostic=None,invalidate=lambda:None):
 client=client or Client()
 async def call(value):
  try:return await client.request(value)
  except P.ServiceError as e:raise Refused(429 if str(e)=='service_rate_limited'else 409 if str(e)in ('privacy_stop_incomplete','privacy_microphone_blocked')else 503,str(e))from None
  except (OSError,TimeoutError):raise Refused(503,'privacy_unavailable')from None
 async def read(request):
  same_origin(request);await control.owner(request)
  value=await call({'op':'status'})if diagnostic is None else await diagnostic(client,{'op':'status'},lambda:call({'op':'status'}),request.headers.get('X-Lumenos-Passive')=='1')
  return web.json_response(value,headers={'Cache-Control':'no-store'})
 async def change(request):
  owner=control.local_owner(request,True);v=await body(request);sensor=request.match_info['sensor'];need(sensor in ('camera','microphone'),404,'privacy_sensor_invalid');need(type(v)is dict and set(v)in ({'allowed'},{'allowed','password'})and type(v.get('allowed'))is bool,400,'privacy_fields_invalid')
  if v['allowed']:
   owner=await control.owner(request,True)
   need('password'in v,401,'privacy_password_required');epoch=await control.password(v['password'],peer=request.remote or 'unknown',priority=owner.get('auth_ticket'),owner=True);need(epoch==owner['epoch']and control.sessions.get(hashed(request.cookies.get(cookie,'')))is owner,401,'owner_session_expired')
  return web.json_response(await mutate({'op':'set','sensor':sensor,'allowed':v['allowed']},sensor))
 async def mutate(v,subject):
  blocking=v.get('op')=='set'and v.get('allowed')is False
  if not blocking:control.rate('privacy-changes',12,60)
  def audit(event):
   try:
    with control.tokens.db:control.tokens.audit(control.utc(),event,subject+':'+v['op'])
    return True
   except Exception:return False
  recorded=audit('privacy.requested')
  need(recorded or blocking,503,'privacy_audit_unavailable')
  invalidate()
  # Blocking the camera ends the owner's live view here, at once (camera_view.py), whatever the
  # helper answered; the reason says "blocked" only when the gate is known closed.
  view=getattr(control,'camera_view',None)if blocking and subject=='camera'else None
  try:r=await call(v)
  except Refused as error:
   if view:view['end_current']('privacy_camera_blocked'if error.code=='privacy_stop_incomplete'else 'camera_unavailable')
   audit('privacy.failed');raise
  finally:invalidate()
  if view:view['end_current']('privacy_camera_blocked')
  need(audit('privacy.changed')and recorded,503,'privacy_audit_unavailable')
  return r
 async def gain(request):
  await control.owner(request,True);v=await body(request);need(type(v)is dict and set(v)=={'percent'}and type(v['percent'])is int and 0<=v['percent']<=100,400,'privacy_gain_invalid');return web.json_response(await mutate({'op':'gain','percent':v['percent']},'microphone'))
 async def meter(request):
  await control.owner(request,True);v=await body(request);need(v=={},400,'privacy_fields_invalid');return web.json_response(await mutate({'op':'meter'},'microphone'))
 app.router.add_get('/owner/privacy',read);app.router.add_post('/owner/privacy/microphone/gain',gain);app.router.add_post('/owner/privacy/microphone/test',meter);app.router.add_post('/owner/privacy/{sensor}',change)
