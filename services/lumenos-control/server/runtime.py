#!/usr/bin/python3
"""Unprivileged HTTPS owner/Display API. PAM is a separate fixed-account helper.
No device, shell, remote fetch, media playback or arbitrary file-write endpoints.
"""
import argparse
import asyncio
import hashlib
import sys
import hmac
import ipaddress
import importlib.util
import json
import os
from pathlib import Path
import secrets
import ssl
import socket
import struct
import pwd
import re
import stat
import time
import signal
from urllib.parse import urlsplit
from aiohttp import web


COOKIE='__Host-lumenos'
OWNER_IDLE_SECONDS=12*3600
OWNER_MAX_SECONDS=24*3600
ORIGIN=web.AppKey('origin',str)
AT=re.compile(r'[a-zA-Z0-9_.\[\]]{0,128}')
def refusal_body(exc):
    at=getattr(exc,'at',None)
    return {'error':exc.code,**({'at':at}if isinstance(at,str)and AT.fullmatch(at)else {})}
def hashed(value):return hashlib.sha256(value.encode()).hexdigest()

def trusted_file(path,*,private=False,root_only=False):
    path=Path(path);need(path.is_absolute(),503,'absolute_file_required')
    owners={0}if root_only else {0,os.getuid()}
    fd=os.open('/',os.O_PATH|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        for part in path.parts[1:-1]:
            need(part not in ('.','..'),503,'file_path_invalid')
            nextfd=os.open(part,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
            os.close(fd);fd=nextfd;s=os.fstat(fd)
            need(s.st_uid in owners and not s.st_mode&0o022,503,'file_ancestor_untrusted')
        file=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=fd)
        try:
            s=os.fstat(file)
            need(stat.S_ISREG(s.st_mode) and s.st_uid in owners and s.st_nlink==1 and 0<s.st_size<=65536 and
                 (stat.S_IMODE(s.st_mode)==0o600 if private else not s.st_mode&0o022),503,'file_untrusted')
            raw=os.read(file,65537);after=os.fstat(file)
            need(len(raw)==s.st_size and (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)==(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns),503,'file_changed')
            return raw
        finally:os.close(file)
    finally:os.close(fd)

def _contract_module():
    import importlib.util
    path=Path(__file__).with_name('contract.py')
    if not path.is_file():path=Path(__file__).resolve().parents[1]/'contract.py'
    spec=importlib.util.spec_from_file_location('lumenos_control_core',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

CORE=_contract_module()
Refused,need,identifier,canonical,parse=CORE.Refused,CORE.need,CORE.identifier,CORE.canonical,CORE.display_parse

def _setup_module():
    spec=importlib.util.spec_from_file_location('control_setup_card',Path(__file__).with_name('setup_card.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
SETUP=_setup_module()
def _face_sleep_module():
    spec=importlib.util.spec_from_file_location('control_face_sleep',Path(__file__).with_name('face_sleep.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
FACE_SLEEP=_face_sleep_module()

class Control(CORE.DisplayCore):
    """HTTPS owner sessions and credential adapter; agent policy is inherited core."""
    # Every change to what the screen is to show bumps seq (cards shown, replaced, dismissed,
    # cleared, expired), so that is where the watchers are told. A watcher must only take note
    # and act later: the core is in the middle of the change (camera_view.py ends a view whose
    # sign is gone this way).
    display_watchers=()
    @property
    def seq(self):return self._seq
    @seq.setter
    def seq(self,value):
        self._seq=value
        for watcher in self.display_watchers:watcher()
    def __init__(self,path,*,auth,sleep=asyncio.sleep,**kwargs):
        super().__init__(path,**kwargs);self.auth=auth;self.sessions={};self.sleep=sleep;self.login_failures=0;self.login_last_failure=0;self.csrf_secret=secrets.token_bytes(32)
        self.setup_card=SETUP.SetupCard(self,need=need)
        self.face_sleep=FACE_SLEEP.FaceSleep(self,face=CORE.FACE)
        self.settings_lock=asyncio.Lock()
        self.app_stage=None  # the one live browser-stage run (apps_stage.py)
    def expire(self):
        super().expire();now=self.clock()
        self.sessions={k:v for k,v in self.sessions.items()if now-v['seen']<OWNER_IDLE_SECONDS and now-v['created']<OWNER_MAX_SECONDS}
    def csrf_for(self,token):
        return hmac.new(self.csrf_secret,token.encode(),'sha256').hexdigest()
    async def password(self,password,*,peer='owner-reauth',priority=None,receipt=False,owner=False):
        self.utc()
        namespace='owner-passwords'if owner else 'passwords';capacity=6 if owner else 4
        self.rate_peer(namespace,peer,capacity,300)
        if self.clock()-self.login_last_failure>300:self.login_failures=0
        if self.login_failures and not owner:await self.sleep(min(2.,.125*2**min(self.login_failures-1,5)))
        need(isinstance(password,str) and 0<len(password.encode())<=256 and not any(c in password for c in '\x00\n\r'),401,'login_failed')
        ticket=None
        try:
            if hasattr(self.auth,'authenticate'):
                result=await asyncio.wait_for(self.auth.authenticate(password,priority),12)
                epoch=result.get('epoch')if result.get('ok')is True else None
                ticket=result.get('ticket')if epoch else None
                need(ticket is None or isinstance(ticket,str)and len(ticket)==64 and all(c in '0123456789abcdef'for c in ticket),503,'authentication_reply_invalid')
            else:epoch=await asyncio.wait_for(self.auth.check(password),12)
        except Refused as error:
            if error.status==503:self.refund_peer(namespace,peer,capacity,300)
            raise
        except Exception:
            self.refund_peer(namespace,peer,capacity,300)
            raise Refused(503,'authentication_unavailable') from None
        if epoch is None:
            self.login_failures=min(8,self.login_failures+1);self.login_last_failure=self.clock()
            raise Refused(401,'login_failed')
        self.login_failures=0
        return (epoch,ticket)if receipt else epoch
    def local_owner(self,request,mutation=True):
        """Dropping authority only: live cookie + Origin/CSRF, no PAM dependency."""
        self.expire();token=request.cookies.get(COOKIE,'');row=self.sessions.get(hashed(token))if len(token)==43 else None
        need(row is not None,401,'owner_login_required')
        if mutation:need(request.headers.get('Origin')==request.app[ORIGIN] and secrets.compare_digest(hashed(request.headers.get('X-CSRF-Token','')),hashed(self.csrf_for(token))),403,'csrf_required')
        row['seen']=self.clock();return row
    async def owner(self,request,mutation=False):
        self.expire();token=request.cookies.get(COOKIE,'');row=self.sessions.get(hashed(token))if len(token)==43 else None
        need(row is not None,401,'owner_login_required')
        try:epoch=await asyncio.wait_for(self.auth.check(),12)
        except Exception:raise Refused(503,'authentication_unavailable') from None
        need(self.sessions.get(hashed(token)) is row,401,'owner_session_expired')
        if epoch is None or epoch!=row['epoch']:
            self.sessions.pop(hashed(token),None);raise Refused(401,'owner_session_expired')
        if mutation:need(request.headers.get('Origin')==request.app[ORIGIN] and secrets.compare_digest(hashed(request.headers.get('X-CSRF-Token','')),hashed(self.csrf_for(token))),403,'csrf_required')
        if mutation or getattr(request,'method',None)!='GET' or request.headers.get('X-Lumenos-Passive')!='1':row['seen']=self.clock()
        return row
    def agent(self,request):
        need(not request.headers.get('Origin') and not request.headers.get('Cookie'),403,'agent_credentials_only')
        token=request.headers.get('Authorization','');need(token.startswith('Bearer '),401,'key_required')
        return self.authenticate_key(token[7:])

async def body(request,parser=None):
    need(request.content_type=='application/json' and not request.headers.get('Content-Encoding'),415,'json_required')
    async with asyncio.timeout(5):return (parser or parse)(await request.read())

def config_policy():
    import importlib.util
    spec=importlib.util.spec_from_file_location('live_config_policy',Path(__file__).with_name('config_policy.py'));policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy);return policy
CONFIG=config_policy()
def validate_networks(values):
    try:return CONFIG.networks(values)
    except ValueError as error:raise Refused(400,str(error))from None

# The owner site is the React build (site-src -> index.html, app.js, app.css). owner.css stays for
# agent.html; face-model.js stays served because it is the shared face model (spec I4).
STATIC={'/':'index.html','/app.js':'app.js','/app.css':'app.css','/owner.css':'owner.css','/manrope.woff2':'manrope.woff2','/manrope-OFL.txt':'manrope-OFL.txt','/outfit.woff2':'outfit.woff2','/outfit-OFL.txt':'outfit-OFL.txt','/face-model.js':'face-model.js','/icon.svg':'icon.svg','/icon-180.png':'icon-180.png','/favicon.ico':'icon-32.png'}
def create_app(control,*,origin,networks,service_client=None,update_client=None,privacy_client=None,voice_client=None,motion_reader=None,apps_client=None,ssh_client=None,camera_view=None,network_reader=None,network_send=None,network_bind=None):
    parsed=urlsplit(origin);need(parsed.scheme=='https' and parsed.hostname and not parsed.path and not parsed.username,400,'https_origin_required')
    spec=importlib.util.spec_from_file_location('live_networks',Path(__file__).with_name('networks_routes.py'))
    network_routes=importlib.util.module_from_spec(spec);spec.loader.exec_module(network_routes)
    access=network_routes.Access(validate_networks(networks),network_reader,network_bind)
    # Added to every reply by the middleware; camera_view.py sets the same ones itself before its stream starts.
    security_headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
            'Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; media-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            'Permissions-Policy':'camera=(), microphone=(), geolocation=()'}
    @web.middleware
    async def boundary(request,handler):
        try:
            peer=request.transport.get_extra_info('peername');ip=ipaddress.ip_address(peer[0])
            allowed=(ip.is_loopback or ip in ipaddress.ip_network('10.0.0.0/8') or ip in ipaddress.ip_network('172.16.0.0/12') or ip in ipaddress.ip_network('192.168.0.0/16') or ip in ipaddress.ip_network('169.254.0.0/16') or ip in ipaddress.ip_network('fc00::/7') or ip in ipaddress.ip_network('fe80::/10'))
            nets=access.admission()
            need(allowed and any(ip in n for n in nets),403,'lan_peer_required')
            need(len(request.headers.getall('Host',[]))==1 and request.headers.get('Host')==parsed.netloc,403,'host_refused')
            need(not any(k in request.headers for k in ('Forwarded','X-Forwarded-For','X-Forwarded-Host')),403,'proxy_headers_refused')
            control.rate_peer('requests',str(ip),120,60)
            transport=request.transport
            access.active[transport]=ip
            try:response=await handler(request)
            finally:access.active.pop(transport,None)
        except Refused as exc:
            control.refusal(exc.code);response=web.json_response(refusal_body(exc),status=exc.status)
        except (asyncio.TimeoutError,TimeoutError):response=web.json_response({'error':'request_timed_out'},status=408)
        except web.HTTPException as exc:response=web.json_response({'error':'route_not_found' if exc.status==404 else 'http_refused'},status=exc.status)
        except Exception:response=web.json_response({'error':'operation_unavailable'},status=503)
        if response.status==429:response.headers['Retry-After']='60'
        response.headers.update(security_headers)
        return response
    app=web.Application(middlewares=[boundary],client_max_size=65536);app[ORIGIN]=origin
    async def login(request):
        need(request.headers.get('Origin')==origin,403,'origin_required')
        value=await body(request);need(set(value)=={'password'},400,'login_fields')
        control.expire();old=request.cookies.get(COOKIE,'');previous_row=control.sessions.get(hashed(old))if len(old)==43 else None
        epoch,ticket=await control.password(value['password'],peer=request.remote or 'unknown',priority=previous_row.get('auth_ticket')if previous_row else None,receipt=True,owner=previous_row is not None)
        control.expire();previous=request.cookies.get(COOKIE,'')
        previous_key=hashed(previous)if len(previous)==43 else None
        candidates={k:v for k,v in control.sessions.items()if k!=previous_key}
        evicted=min(candidates,key=lambda k:(candidates[k]['seen'],candidates[k]['created'],k))if len(candidates)>=16 else None
        token=secrets.token_urlsafe(32);csrf=control.csrf_for(token);now=control.clock()
        audit_utc=control.utc()
        with control.tokens.db:
            control.setup_card.first_login()
            if evicted:control.tokens.audit(audit_utc,'owner.session-evicted')
            control.tokens.audit(audit_utc,'owner.login')
        if previous_key:control.sessions.pop(previous_key,None)
        if evicted:control.sessions.pop(evicted,None)
        control.sessions[hashed(token)]={'epoch':epoch,'created':now,'seen':now,'auth_ticket':ticket}
        response=web.json_response({'csrf':csrf});response.set_cookie(COOKIE,token,secure=True,httponly=True,samesite='Strict',path='/');return response
    def same_origin(request):
        sent_origin=request.headers.get('Origin')
        need(sent_origin==origin or sent_origin is None and request.headers.get('Sec-Fetch-Site')=='same-origin',403,'same_origin_required')
    async def owner_state(request):
        same_origin(request)
        await control.owner(request)
        revision,value=control.read_settings(control.owner_principal)
        return web.json_response({'csrf':control.csrf_for(request.cookies[COOKIE]),'keys':control.list_keys(control.owner_principal),'revision':revision,'settings':value,
                                  'api_url':origin+'/v1','certificate_sha256':getattr(control,'certificate_sha256',None),'capabilities':{'updates':True,'apps':False,'media':False,'audio':False,'camera_view':True},'face':control.owner_view(control.owner_principal),'presence':service_adapters['presence'](),'display_awake':bool(indicator_for(control).awake()),'display_sleep_hours':control.face_sleep.sleeping()})
    async def logout(request):
        # Dropping authority needs only the live cookie + exact Origin + CSRF; it must not depend on PAM being available.
        control.expire();token=request.cookies.get(COOKIE,'');row=control.sessions.get(hashed(token))if len(token)==43 else None
        need(row is not None,401,'owner_login_required')
        need(request.headers.get('Origin')==origin and secrets.compare_digest(hashed(request.headers.get('X-CSRF-Token','')),hashed(control.csrf_for(token))),403,'csrf_required')
        control.sessions.pop(hashed(token),None)
        response=web.json_response({'status':'logged_out'});# Expire the cookie with set_cookie: del_cookie only takes secure/httponly/samesite on aiohttp >= 3.10.
        response.set_cookie(COOKIE,'',max_age=0,expires='Thu, 01 Jan 1970 00:00:00 GMT',secure=True,httponly=True,samesite='Strict',path='/');return response
    async def create_key(request):
        owner=await control.owner(request,True);control.rate('reauth',10,300);value=await body(request)
        need(set(value)=={'name','scopes','expires_at','password'},400,'key_fields')
        need(await control.password(value['password'],peer=request.remote or 'unknown',priority=owner.get('auth_ticket'),owner=True)==owner['epoch'],401,'owner_session_expired')
        need(control.sessions.get(hashed(request.cookies.get(COOKIE,''))) is owner,401,'owner_session_expired')
        row=control.create_key(control.owner_principal,value['name'],value['scopes'],value['expires_at']);return web.json_response(row,status=201)
    async def revoke_key(request):
        owner=await control.owner(request,True);control.rate('reauth',10,300);value=await body(request)
        need(set(value)=={'password'} and identifier(request.match_info['id']),400,'revoke_fields')
        need(await control.password(value['password'],peer=request.remote or 'unknown',priority=owner.get('auth_ticket'),owner=True)==owner['epoch'],401,'owner_session_expired')
        need(control.sessions.get(hashed(request.cookies.get(COOKIE,''))) is owner,401,'owner_session_expired');key=request.match_info['id']
        control.revoke(control.owner_principal,key)
        return web.json_response({'status':'revoked'})
    async def settings(request):
        owner=await control.owner(request,True);value=await body(request)
        need(set(value)=={'revision','settings'} and type(value['revision'])is int,400,'settings_fields')
        async with control.settings_lock:
            control.expire();need(control.sessions.get(hashed(request.cookies.get(COOKIE,'')))is owner,401,'owner_session_expired')
            try:before=await service_adapters['read_idle']()
            except Exception:before={}
            control.expire();need(control.sessions.get(hashed(request.cookies.get(COOKIE,'')))is owner,401,'owner_session_expired')
            result=control.save_settings(control.owner_principal,value['settings'],value['revision'])
            try:
                applied=await service_adapters['apply_idle'](value['settings']['idleSleepSec'],before.get('token'))
                result['idle_apply']={'state':'applied'if applied.get('idleSleepSec')==value['settings']['idleSleepSec']else 'unconfirmed'}
            except Exception:result['idle_apply']={'state':'unconfirmed'}
            return web.json_response(result)
    async def setup_read(request):
        same_origin(request);await control.owner(request)
        return web.json_response(control.setup_card.snapshot(owner=True))
    async def setup_change(request):
        await control.owner(request,True)
        return web.json_response(control.setup_card.save(await body(request)))
    FACE=CORE.FACE
    async def face_read(request):
        same_origin(request);await control.owner(request)
        return web.json_response(control.owner_face(control.owner_principal))
    async def face_change(request):
        # Session + exact Origin + CSRF; no password re-entry (history and reset make every change reversible).
        # Face bodies have their own bound (CORE.face_body: a 48 KiB document plus the wrapper), not the generic one.
        await control.owner(request,True);value=await body(request,CORE.face_body);op=request.path[len('/owner/face'):]
        shape={'':{'revision','face'},'/reset':{'revision'},'/revert':{'revision','to'},'/preview':{'face'},'/preview/clear':set()}[op]
        if op=='/preview'and 'page'in value:shape={'face','page'}
        need(set(value)==shape and all(type(value[k])is int for k in shape&{'revision','to'})and('face'not in shape or isinstance(value['face'],dict))and('page'not in shape or isinstance(value['page'],str)),400,'face_fields')
        if op=='':result=control.save_face(control.owner_principal,value['face'],value['revision'])
        elif op=='/reset':result=control.reset_face(control.owner_principal,value['revision'])
        elif op=='/revert':result=control.revert_face(control.owner_principal,value['revision'],value['to'])
        elif op=='/preview':result=control.preview_face(control.owner_principal,value['face'],value.get('page'))
        else:return web.json_response(control.clear_preview(control.owner_principal))
        return web.json_response({**result,'warnings':FACE.warnings(FACE.upgrade(value['face']))}if 'face'in value else result)
    async def show(request):
        client=control.agent(request);value=await body(request)
        result=control.action(client,request.headers.get('Idempotency-Key'),request.path.rsplit('/',1)[-1],value)
        return web.json_response(result,status=200 if request.path.endswith('/clear')else 201)
    async def delete(request):
        grant=control.agent(request)
        return web.json_response(control.delete(grant,request.match_info['id']))
    async def state(request):
        grant=control.agent(request)
        value=control.state(grant);value['docs']={'skill':origin+'/agent/skill.md','openapi':origin+'/openapi.json'}
        return web.json_response(value)
    async def health(request):
        return web.json_response({'schema':1,'clock':'ready'if control.clock_ready()else 'waiting_for_time_sync'})
    async def openapi(request):
        path=Path(__file__).with_name('site')/'openapi.json'
        if path.is_file():raw=path.read_bytes()
        else:
            import importlib.util
            spec=importlib.util.spec_from_file_location('live_openapi',Path(__file__).with_name('openapi_spec.py'));api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
            raw=json.dumps(api.build(),sort_keys=True).encode()
        return web.Response(body=raw,content_type='application/json',charset='utf-8')
    async def agent_docs(request):
        if request.path=='/agent/skill.md':
            source=Path(__file__).with_name('site')/'skill.md'
            here=Path(__file__).resolve().parent
            if not source.is_file() and here.name=='server' and here.parent.name=='lumenos-control' and here.parent.parent.name=='services':
                source=here.parents[2]/'agents/skills/lumenos-mirror/SKILL.md'
            try:raw=source.read_bytes()
            except OSError:raise Refused(503,'documentation_unavailable')from None
            return web.Response(body=raw,content_type='text/markdown',charset='utf-8')
        return web.Response(body=Path(__file__).with_name('site').joinpath('agent.html').read_bytes(),content_type='text/html',charset='utf-8')
    async def static(request):
        name=STATIC.get(request.path)
        need(name is not None,404,'route_not_found')
        return web.Response(body=Path(__file__).with_name('site').joinpath(name).read_bytes(),content_type={'index.html':'text/html','app.js':'text/javascript','app.css':'text/css','owner.css':'text/css','manrope.woff2':'font/woff2','manrope-OFL.txt':'text/plain','outfit.woff2':'font/woff2','outfit-OFL.txt':'text/plain','face-model.js':'text/javascript','icon.svg':'image/svg+xml','icon-180.png':'image/png','icon-32.png':'image/png'}[name])
    app.router.add_get('/openapi.json',openapi)
    app.router.add_get('/agent/skill.md',agent_docs);app.router.add_get('/agent/',agent_docs)
    app.router.add_get('/health',health)
    for path in STATIC:app.router.add_get(path,static)
    app.router.add_post('/owner/login',login);app.router.add_post('/owner/logout',logout);app.router.add_get('/owner/state',owner_state)
    app.router.add_post('/owner/keys',create_key);app.router.add_delete('/owner/keys/{id}',revoke_key);app.router.add_put('/owner/settings',settings)
    app.router.add_get('/owner/setup',setup_read);app.router.add_put('/owner/setup',setup_change)
    app.router.add_get('/owner/face',face_read);app.router.add_put('/owner/face',face_change)
    for path in ('reset','revert','preview','preview/clear'):app.router.add_post('/owner/face/'+path,face_change)
    spec=importlib.util.spec_from_file_location('live_service_routes',Path(__file__).with_name('service_routes.py'))
    routes=importlib.util.module_from_spec(spec);spec.loader.exec_module(routes)
    service_adapters=routes.install(app,control,web=web,need=need,Refused=Refused,body=body,same_origin=same_origin,client=service_client,cookie=COOKIE,hashed=hashed,motion_reader=motion_reader,display_state=lambda:indicator_for(control).awake())
    spec=importlib.util.spec_from_file_location('live_update_routes',Path(__file__).with_name('updates_routes.py'))
    updates=importlib.util.module_from_spec(spec);spec.loader.exec_module(updates)
    updates.install(app,control,web=web,need=need,Refused=Refused,body=body,same_origin=same_origin,client=update_client,cookie=COOKIE,hashed=hashed,diagnostic=service_adapters['diagnostic'],invalidate=service_adapters['invalidate'])
    spec=importlib.util.spec_from_file_location('live_privacy_routes',Path(__file__).with_name('privacy_routes.py'))
    privacy=importlib.util.module_from_spec(spec);spec.loader.exec_module(privacy)
    privacy_client=privacy_client or privacy.Client()
    privacy.install(app,control,web=web,need=need,Refused=Refused,body=body,same_origin=same_origin,client=privacy_client,cookie=COOKIE,hashed=hashed,diagnostic=service_adapters['diagnostic'],invalidate=service_adapters['invalidate'])
    ssh_keys=sys.modules.get('lumenos_ssh_routes')
    if ssh_keys is None:
        spec=importlib.util.spec_from_file_location('lumenos_ssh_routes',Path(__file__).with_name('ssh_routes.py'))
        ssh_keys=importlib.util.module_from_spec(spec);sys.modules['lumenos_ssh_routes']=ssh_keys;spec.loader.exec_module(ssh_keys)
    network_routes.install(app,control,access,web=web,need=need,Refused=Refused,body=body,same_origin=same_origin,cookie=COOKIE,hashed=hashed,send=network_send)
    ssh_keys.install(app,control,web=web,need=need,Refused=Refused,body=body,same_origin=same_origin,client=ssh_client,cookie=COOKIE,hashed=hashed)
    spec=importlib.util.spec_from_file_location('live_voice_routes',Path(__file__).with_name('voice_routes.py'))
    voice=importlib.util.module_from_spec(spec);spec.loader.exec_module(voice)
    voice.install(app,control,web=web,need=need,Refused=Refused,body=body,same_origin=same_origin,client=voice_client,service_client=service_client,cookie=COOKIE,hashed=hashed,indicator=indicator_for(control))
    apps=sys.modules.get('lumenos_apps_routes')
    if apps is None:
        spec=importlib.util.spec_from_file_location('lumenos_apps_routes',Path(__file__).with_name('apps_routes.py'))
        apps=importlib.util.module_from_spec(spec);sys.modules['lumenos_apps_routes']=apps;spec.loader.exec_module(apps)
    # The display receipt functions, shared by the app routes and the owner camera view.
    receipt=dict(awake=lambda:bool(indicator_for(control).awake()),confirm_card=lambda p,i,r,*timeout,stage=False:indicator_for(control).wait_card(p,i,r,control.generation,*timeout,stage=stage),card_visible=lambda p,i,r,stage=False:indicator_for(control).card_visible(p,i,r,control.generation,stage))
    def exception_refusal():
        indicator = indicator_for(control)
        state = indicator.awake
        if (not state() or getattr(state, 'quiet', True) is not False
                or (control.face_sleep.current() or {}).get('mode') not in ('pass', 'full')):
            return 'display_not_awake'
        # The listening glyph stays above the picture. A modal or camera sign owns the foreground.
        if (indicator.native.phase != 'software'
                or (indicator.voice is not None and indicator.voice['state'] != 'answered')
                or ('platform_camera', 'viewing') in control.messages):
            return 'app_display_busy'
        return None

    apps.install(app,control,exception_refusal=exception_refusal,web=web,need=need,Refused=Refused,body=body,same_origin=same_origin,client=apps_client,cookie=COOKIE,hashed=hashed,validate=CORE.validate_display,**receipt)
    camera=sys.modules.get('lumenos_camera_view')
    if camera is None:
        spec=importlib.util.spec_from_file_location('lumenos_camera_view',Path(__file__).with_name('camera_view.py'))
        camera=importlib.util.module_from_spec(spec);sys.modules['lumenos_camera_view']=camera;spec.loader.exec_module(camera)
    # camera_view: test seams only (connect, privacy, feed_path, trust_root, boot_id, panel_lit); production passes nothing.
    # panel_lit: the root dimmer's read-back record /run/lumenos/backlight.json (applied light, not the policy's intent).
    # The camera gate is root-only, so the view asks the same root privacy helper the Privacy page does.
    # The owner's view is the one owner wake: its receipt functions also count a screen the shared dim policy lit for it in the face Sleep window.
    wake_receipt=dict(awake=lambda:indicator_for(control).lit(True),card_visible=lambda p,i,r:indicator_for(control).card_visible(p,i,r,control.generation,owner_wake=True))
    camera.install(app,control,web=web,need=need,Refused=Refused,same_origin=same_origin,cookie=COOKIE,hashed=hashed,validate=CORE.validate_display,headers=security_headers,privacy_client=privacy_client,**wake_receipt,**{'panel_lit':INDICATOR.PanelState(clock=control.clock),**(camera_view or {})})
    for path in ('show','notify','clear'):app.router.add_post('/v1/'+path,show)
    app.router.add_delete('/v1/show/{id}',delete);app.router.add_get('/v1/state',state)
    return app

def _indicator_module():
    spec=importlib.util.spec_from_file_location('live_indicator',Path(__file__).with_name('indicator.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
INDICATOR=_indicator_module()
def indicator_for(control):
    """The one wake-word indicator state of this daemon (feed, ACK, adapter socket, Voice status)."""
    if getattr(control,'indicator',None)is None:
        control.indicator=INDICATOR.Indicator(clock=control.clock,utc=control._utc,generation=control.generation,toast=INDICATOR.toast_publisher(control,CORE.validate_display))
    return control.indicator

def _apps_stage_module():
    if 'lumenos_apps_stage'not in sys.modules:
        spec=importlib.util.spec_from_file_location('lumenos_apps_stage',Path(__file__).with_name('apps_stage.py'))
        module=importlib.util.module_from_spec(spec);sys.modules['lumenos_apps_stage']=module;spec.loader.exec_module(module)
    return sys.modules['lumenos_apps_stage']
APPS_STAGE=_apps_stage_module()
def create_kiosk_app(control,*,uid):
    """Separate Unix listener. Kernel credentials, never network headers, grant access."""
    indicator=indicator_for(control)
    @web.middleware
    async def peer(request,handler):
        try:
            sock=request.transport.get_extra_info('socket')
            credentials=struct.unpack('3i',sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            need(credentials[1]==uid,403,'kiosk_peer_required')
            return await handler(request)
        except Refused as exc:return web.json_response({'error':exc.code},status=exc.status)
    app=web.Application(middlewares=[peer],client_max_size=4096)
    def schema(request,allowed):
        # No query = schema 1 (API3). API4 negotiates schema=2 on both the poll and the fetch; anything else is refused.
        keys=list(request.query.keys())
        need(all(k in allowed for k in keys)and len(keys)==len(set(keys))and request.query.get('schema',None)in (None,'2'),400,'schema_invalid')
        return 2 if request.query.get('schema')=='2'else 1
    compact=lambda value:json.dumps(value,separators=(',',':'))
    async def feed(request):
        version=schema(request,{'layout','schema'})
        control.touch_surface(control.kiosk_principal,layout=request.query.get('layout'))
        revision,value=control.read_settings(control.kiosk_principal)
        frame=control.frame(control.kiosk_principal)
        frame['paint_epoch']=indicator.native.paint_epoch
        return web.json_response({'display':frame,'settings':value,'revision':revision,'face_tag':control.face_tag(version),'setup':control.setup_card.snapshot(),'face_sleep':control.face_sleep.current(),
            # What /ack accepts beyond the four legacy keys. A renderer sends the optional card receipt only while
            # the latest feed advertises it, so a newer UI on an older control keeps the legacy ACK shape.
            # stage: the card receipt may carry card.stage (the full-screen stage layer is painted), required for a stage card.
            'ack':{'card':True,'epoch':True,'stage':True},
            # The app picture the page may show full screen with its stage revision, seconds and optional without_card flag.
            # Its bytes are the fixed reads /stage/clip and /stage/poster, valid only for this run.
            'stage':APPS_STAGE.feed(control),**indicator.feed()},headers={'Cache-Control':'no-store'})
    async def indicator_feed(request):
        # The light poll for the mic glyph and the voice modal (level bars): no face or card work.
        need(not request.query,400,'schema_invalid');return web.json_response(indicator.feed(),headers={'Cache-Control':'no-store'})
    async def ack(request):
        # What the renderer actually drew. Only this kiosk principal (peer uid checked above) can confirm.
        value=await body(request)
        need(isinstance(value,dict)and set(value)-{'card','epoch'}=={'indicator_seq','voice_seq','indicator','voice'},400,'ack_invalid')
        need('epoch'not in value or isinstance(value['epoch'],str)and INDICATOR.GENERATION.fullmatch(value['epoch'])is not None,400,'ack_invalid')
        try:indicator.acknowledge(value['indicator_seq'],value['voice_seq'],value['indicator'],value['voice'],value.get('card'),value.get('epoch'))
        except INDICATOR.IndicatorError:raise Refused(400,'ack_invalid')from None
        return web.json_response({'status':'acknowledged'})
    async def face(request):
        # Fetched only at boot and when face_tag changes; the poll carries just the ~20-byte tag. Compact JSON: a 48 KiB
        # document plus the envelope stays inside the web proxy's 64 KiB reply bound.
        tag,value,expires_in_ms=control.face_document(control.kiosk_principal,schema(request,{'schema'}))
        return web.json_response({'tag':tag,'face':value,'expires_in_ms':expires_in_ms},headers={'Cache-Control':'no-store'},dumps=compact)
    async def dismiss(request):
        value=await body(request)
        need(set(value)=={'publisher','id','revision'}and identifier(value['publisher'])and identifier(value['id'])and type(value['revision'])is int,400,'dismiss_invalid')
        control.dismiss(control.kiosk_principal,value['publisher'],value['id'],value['revision']);return web.json_response({'status':'dismissed'})
    app.router.add_get('/display',feed);app.router.add_get('/face',face);app.router.add_post('/dismiss',dismiss)
    app.router.add_get('/indicator',indicator_feed);app.router.add_post('/ack',ack)
    APPS_STAGE.install_kiosk(app,control,web=web,need=need)
    return app

INDICATOR_SOCKET=Path('/run/lumenos-indicator/wakeword.sock')
async def start_indicator(control,mirror,*,path=INDICATOR_SOCKET):
    """The wake-word adapter listener. Optional: without the wake-word user or the tmpfiles
    directory the owner site and the display API run as before and the daemon refuses to listen."""
    indicator=indicator_for(control)
    try:
        wakeword=pwd.getpwnam('lumenos-wakeword')
        # Microphone consent needs a trusted, fresh, known-awake display (contract 7.2).
        indicator.awake=INDICATOR.DisplayState(owners={0,mirror.pw_uid},utc=control._utc,clock=control.clock)
        return await INDICATOR.serve(indicator,path,allowed_uid=wakeword.pw_uid,group=wakeword.pw_gid)
    except (KeyError,OSError,INDICATOR.IndicatorError)as error:
        print('lumenos-control: wake-word indicator adapter unavailable: '+type(error).__name__,flush=True);return None

class PamClient:
    def __init__(self,path):self.path=path
    async def _query(self,line):
        reader,writer=await asyncio.open_unix_connection(self.path,limit=4096)
        try:
            peer=writer.get_extra_info('socket').getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12)
            need(struct.unpack('3i',peer)[1]==0,503,'auth_peer_not_root')
            writer.write(line+b'\n');await writer.drain()
            raw=await reader.readline();need(len(raw)<=4096,503,'auth_reply_invalid');value=json.loads(raw)
            need('retry_after'not in value,429,'authentication_backoff')
            return value
        finally:writer.close();await writer.wait_closed()
    async def check(self,password=None):
        value=await self._query(b'E'if password is None else b'A'+password.encode())
        return value.get('epoch')if value.get('ok')is True else None
    async def authenticate(self,password,priority=None):
        need(priority is None or isinstance(priority,str)and len(priority)==64 and all(c in '0123456789abcdef'for c in priority),503,'auth_priority_invalid')
        return await self._query(b'A'+password.encode()if priority is None else b'P'+priority.encode()+b'\t'+password.encode())

def read_networks(path, cfg):
    raw=trusted_file(path,root_only=True)
    current=parse(raw)
    _,nets=CONFIG.validate(current)
    # Only the allowlist may change live. Other settings require a restart.
    need(all(current[k]==v for k,v in cfg.items() if k!='networks'),503,'networks_unavailable')
    return raw,nets


def main():
    p=argparse.ArgumentParser();p.add_argument('--config',required=True);args=p.parse_args()
    need(os.geteuid()!=0,503,'web_process_must_be_unprivileged')
    cfg=parse(trusted_file(args.config,root_only=True))
    try:addr,_=CONFIG.validate(cfg)
    except ValueError as error:raise Refused(400,str(error))from None
    trusted_file(cfg['cert']);trusted_file(cfg['key'],private=True)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.minimum_version=ssl.TLSVersion.TLSv1_2;ctx.load_cert_chain(cfg['cert'],cfg['key'])
    control=Control(Path(cfg['state']),auth=PamClient(cfg['auth_socket']))
    cert=ssl.PEM_cert_to_DER_cert(trusted_file(cfg['cert']).decode('ascii'))
    control.certificate_sha256=hashlib.sha256(cert).hexdigest()
    control.setup_card.configure(cfg['origin'],str(addr),control.certificate_sha256)
    async def run():
        mirror=pwd.getpwnam('mirror')
        app=create_app(control,origin=cfg['origin'],networks=cfg['networks'],network_reader=lambda:read_networks(args.config,cfg),network_bind=cfg['bind'])
        runner=web.AppRunner(app,access_log=None,max_line_size=2048,max_field_size=4096,max_headers=32,keepalive_timeout=10)
        local=web.AppRunner(create_kiosk_app(control,uid=mirror.pw_uid),access_log=None)
        await runner.setup();await local.setup()
        path=Path(cfg['kiosk_socket']);indicator_server=None;face_sleep_task=None
        need(not path.exists() and not path.is_symlink(),503,'kiosk_socket_already_exists')
        try:
            await web.UnixSite(local,str(path)).start();os.chmod(path,0o660)
            indicator_server=await start_indicator(control,mirror)
            await web.TCPSite(runner,str(addr),cfg['port'],ssl_context=ctx,shutdown_timeout=5).start()
            control.setup_card.listening=True
            face_sleep_task=asyncio.create_task(FACE_SLEEP.publish(control))
            stop=asyncio.Event()
            for sig in (signal.SIGTERM,signal.SIGINT):asyncio.get_running_loop().add_signal_handler(sig,stop.set)
            await stop.wait()
        finally:
            control.setup_card.listening=False
            if face_sleep_task is not None:
                face_sleep_task.cancel()
                try:await face_sleep_task
                except asyncio.CancelledError:pass
            if indicator_server is not None:indicator_server.close()
            await runner.cleanup();await local.cleanup()
            if path.exists() and stat.S_ISSOCK(path.lstat().st_mode):path.unlink()
    try:asyncio.run(run())
    finally:control.close()
if __name__=='__main__':main()
