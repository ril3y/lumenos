"""Owner-cookie service endpoints. Agent grants never enter this adapter."""
import asyncio
import importlib.util
import json
from pathlib import Path
import socket
import struct

spec=importlib.util.spec_from_file_location('owner_service_policy',Path(__file__).with_name('service_policy.py'));P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)

class Client:
    def __init__(self,path='/run/lumenos-service-control.sock',registry='/usr/share/lumenos/services'):
        self.path=path;self.registry=registry
    def entries(self):return P.load_registry(self.registry)
    def _request(self,value):
        limit=131072 if value.get('op')=='snapshot'else 32768
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)as conn:
            conn.settimeout(40);conn.connect(self.path)
            _,uid,_=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12));P.require(uid==0,'service_peer_refused')
            conn.sendall((json.dumps(value)+'\n').encode());raw=b''
            while b'\n'not in raw and len(raw)<=limit:
                chunk=conn.recv(limit+1-len(raw))
                if not chunk:break
                raw+=chunk
            P.require(raw.endswith(b'\n')and raw.count(b'\n')==1,'service_reply_invalid');reply=P.parse(raw,limit)
            P.require(isinstance(reply,dict)and type(reply.get('ok'))is bool,'service_reply_invalid')
            if not reply['ok']:
                code=reply.get('error');raise P.ServiceError(code if isinstance(code,str)and code.startswith('service_')and len(code)<80 else 'service_unavailable')
            if value.get('op')=='snapshot':
                P.require(set(reply)=={'ok','services'}and isinstance(reply['services'],list)and len(reply['services'])<=32 and all(isinstance(x,dict)for x in reply['services']),'service_reply_invalid');return reply['services']
            if value.get('op')in ('display-settings','set-idle'):
                P.require(set(reply)=={'ok','display'}and isinstance(reply['display'],dict),'service_reply_invalid');return reply['display']
            P.require(set(reply)=={'ok','service'}and isinstance(reply['service'],dict),'service_reply_invalid');return reply['service']
    async def request(self,value):return await asyncio.to_thread(self._request,value)
    async def snapshot(self):return await self.request({'op':'snapshot'})

def install(app,control,*,web,need,Refused,body,same_origin,client=None,cookie,hashed,motion_reader=None,display_state=lambda:False):
    client=client or Client()
    if motion_reader is None:
        spec=importlib.util.spec_from_file_location('owner_motion_status',Path(__file__).with_name('motion_status.py'));motion=importlib.util.module_from_spec(spec);spec.loader.exec_module(motion)
        source=motion.Source();motion_reader=lambda:source.sample(control._utc(),control.clock())
    async def entries():
        try:return await asyncio.to_thread(client.entries)
        except (P.ServiceError,OSError):raise Refused(503,'service_registry_unavailable')from None
    async def call(value):
        try:return await client.request(value)
        except P.ServiceError as exc:
            code=str(exc);status=429 if code=='service_rate_limited'else 409 if code in ('service_conflict','service_is_off','service_mode_unconfirmed','service_start_unconfirmed','service_stop_unconfirmed','service_registry_changed','service_not_configured','service_privacy_blocked')else 503
            raise Refused(status,code)from None
        except (OSError,TimeoutError):raise Refused(503,'service_unavailable')from None
    async def read(request):
        same_origin(request);await control.owner(request)
        if hasattr(client,'snapshot'):
            try:result=await client.snapshot()
            except (P.ServiceError,OSError,TimeoutError):raise Refused(503,'service_unavailable')from None
            return web.json_response({'services':result,'presence':motion_reader()})
        rows=await entries();result=[]
        for id,row in rows.items():
            try:result.append(await call({'op':'status','id':id}))
            except Refused as exc:result.append({k:row[k]for k in ('id','name','description','uses','conflicts')}|{'available':False,'error':exc.code,'mode':'unknown','active':'unknown','sub':'unknown','requires_ok':False})
        return web.json_response({'services':result,'presence':motion_reader()})
    async def change(request):
        owner=await control.owner(request,True);value=await body(request);id=request.match_info['id'];rows=await entries()
        need(id in rows,404,'service_unknown')
        need(isinstance(value,dict)and set(value)in ({'action'},{'action','password'},{'mode'},{'mode','password'}),400,'service_fields_invalid')
        mode=value.get('mode');action=value.get('action')
        need(mode in P.MODES if 'mode'in value else action in ('start','stop','restart'),400,'service_action_invalid')
        control.rate('service-changes',12,60)
        protected=bool(set(rows[id]['uses'])&{'camera','microphone'})and (mode in ('manual','automatic')or action in ('start','restart'))
        if protected:
            need('password'in value,401,'service_password_required')
            epoch=await control.password(value['password'],peer=request.remote or 'unknown',priority=owner.get('auth_ticket'),owner=True)
            need(epoch==owner['epoch']and control.sessions.get(hashed(request.cookies.get(cookie,'')))is owner,401,'owner_session_expired')
        # Audit durable intent before the privilege boundary; no password, cookie, body or token is logged.
        need(control.sessions.get(hashed(request.cookies.get(cookie,'')))is owner,401,'owner_session_expired')
        subject=id+':'+(mode or action)+'@'+hashed(request.cookies.get(cookie,''))[:16]
        with control.tokens.db:control.tokens.audit(control.utc(),'service.requested',subject)
        try:
            result=await call({'op':'mode','id':id,'mode':mode,'policy':P.policy_pin(rows[id])}if mode else {'op':action,'id':id,'policy':P.policy_pin(rows[id])})
        except Refused:
            with control.tokens.db:control.tokens.audit(control.utc(),'service.failed',subject)
            raise
        with control.tokens.db:control.tokens.audit(control.utc(),'service.changed',subject)
        return web.json_response({'service':result})
    async def observations(request):
        same_origin(request);await control.owner(request)
        rows=await entries();need('presence-cam'in rows,503,'service_registry_unavailable')
        service=await call({'op':'status','id':'presence-cam'})
        evidence=motion_reader()
        return web.json_response({'schema':1,'service':service,'presence':evidence,'observed_mono_ms':int(control.clock()*1000)},headers={'Cache-Control':'no-store'})
    async def display(request):
        same_origin(request);await control.owner(request)
        result=await call({'op':'display-settings'});_,settings=control.read_settings(control.owner_principal)
        return web.json_response({**result,'requested_idle':settings['idleSleepSec'],'presence':motion_reader(),'display_awake':bool(display_state())})
    async def read_idle():return await call({'op':'display-settings'})
    async def apply_idle(seconds,expected):return await call({'op':'set-idle','seconds':seconds,'expected':expected})
    app.router.add_get('/owner/services',read);app.router.add_post('/owner/services/{id}',change)
    app.router.add_get('/owner/services/presence-cam/observations',observations)
    app.router.add_get('/owner/display',display)
    return {'apply_idle':apply_idle,'read_idle':read_idle,'presence':motion_reader}
