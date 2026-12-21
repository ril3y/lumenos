#!/usr/bin/python3
"""Unprivileged HTTPS owner/Display API. PAM is a separate fixed-account helper.
No device, shell, remote fetch, media playback or arbitrary file-write endpoints.
"""
import argparse
import asyncio
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import secrets
import sqlite3
import ssl
import socket
import struct
import pwd
import stat
import time
import signal
from urllib.parse import urlsplit
from aiohttp import web
from schema import Refused,need,identifier,canonical,parse,display

SCOPES={'cards:write','state:read'}
COOKIE='__Host-lumenos'
ORIGIN=web.AppKey('origin',str)
def hashed(value):return hashlib.sha256(value.encode()).hexdigest()

def private_dir(path):
    path=Path(path);info=path.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid() and stat.S_IMODE(info.st_mode)==0o700,503,'state_directory_not_private')
    return path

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

class Store:
    def __init__(self,path):
        private_dir(path)
        target=path/'control.sqlite'
        fd=os.open(target,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,0o600)
        try:
            s=os.fstat(fd);need(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600,503,'store_not_private')
        finally:os.close(fd)
        self.db=sqlite3.connect(target)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS keys(id TEXT PRIMARY KEY, hash TEXT UNIQUE, name TEXT, scopes TEXT, created REAL, expires REAL, last_used REAL);
        CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER, value TEXT);
        INSERT OR IGNORE INTO settings VALUES(1,0,'{"units":"F","idleSleepSec":60}');
        CREATE TABLE IF NOT EXISTS metadata(id INTEGER PRIMARY KEY CHECK(id=1), utc REAL);
        CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, ts REAL, event TEXT, subject TEXT);''')
        self.db.commit()
    def audit(self,utc,event,subject=''):
        self.db.execute('INSERT INTO audit(ts,event,subject) VALUES(?,?,?)',(utc,event,subject))
        self.db.execute('DELETE FROM audit WHERE seq <= (SELECT COALESCE(MAX(seq),0)-2048 FROM audit)')
    def create(self,name,scopes,expiry,utc):
        need(isinstance(name,str) and name.isprintable() and 0<len(name.encode())<=64,400,'key_name')
        need(isinstance(scopes,list) and bool(scopes) and all(isinstance(s,str)for s in scopes) and set(scopes)<=SCOPES,400,'key_scopes')
        need(expiry is None or type(expiry) in (int,float) and math.isfinite(expiry) and utc<expiry<=utc+366*86400,400,'key_expiry')
        need(self.db.execute('SELECT COUNT(*) FROM keys').fetchone()[0]<64,409,'key_limit')
        token=secrets.token_urlsafe(32);keyid=secrets.token_hex(16)
        with self.db:
            self.db.execute('INSERT INTO keys VALUES(?,?,?,?,?,?,NULL)',(keyid,hashed(token),name,canonical(sorted(set(scopes))),utc,expiry))
            self.audit(utc,'key.created',keyid)
        return {'id':keyid,'key':token,'name':name,'scopes':sorted(set(scopes)),'expires_at':expiry}
    def lookup(self,token,utc):
        if not isinstance(token,str)or len(token)!=43:return None
        row=self.db.execute('SELECT id,name,scopes,expires FROM keys WHERE hash=?',(hashed(token),)).fetchone()
        if not row or row[3]is not None and row[3]<=utc:return None
        return {'id':row[0],'name':row[1],'scopes':json.loads(row[2])}
    def listing(self):
        return [dict(id=r[0],name=r[1],scopes=json.loads(r[2]),created=r[3],expires_at=r[4],last_used=r[5])for r in self.db.execute('SELECT id,name,scopes,created,expires,last_used FROM keys ORDER BY created')]
    def close(self):self.db.close()

class Control:
    def __init__(self,path,*,auth,clock=time.monotonic,utc=time.time):
        self.tokens=Store(path);self.auth=auth;self.clock=clock;self._utc=utc
        old=self.tokens.db.execute('SELECT utc FROM metadata WHERE id=1').fetchone()
        self.utc_high=old[0]if old else 0.;self.persisted_utc=self.utc_high
        try:self.utc()
        except Exception:self.tokens.close();raise
        self.sessions={};self.messages={};self.idempotency={};self.buckets={};self.revisions={};self.refusal_times={}
        self.generation=secrets.token_hex(16);self.seq=0;self.face_seen=None;self.bucket_sweep=0
    def utc(self):
        now=self._utc();need(math.isfinite(now) and now>=1767225600 and now+5>=self.utc_high,503,'trusted_clock_required')
        self.utc_high=max(now,self.utc_high)
        if self.utc_high-self.persisted_utc>=1:
            with self.tokens.db:self.tokens.db.execute('INSERT OR REPLACE INTO metadata VALUES(1,?)',(self.utc_high,))
            self.persisted_utc=self.utc_high
        return self.utc_high
    def close(self):self.tokens.close()
    def rate(self,key,capacity=30,seconds=60):
        now=self.clock()
        if now-self.bucket_sweep>=60:
            self.buckets={k:v for k,v in self.buckets.items()if now-v[1]<600};self.bucket_sweep=now
        old,when=self.buckets.get(key,(capacity,now));value=min(capacity,old+max(0,now-when)*capacity/seconds)
        need(value>=1,429,'rate_limited');need(key in self.buckets or len(self.buckets)<1024,429,'rate_limit_capacity')
        self.buckets[key]=(value-1,now)
    def refusal(self,code):
        now=self.clock()
        if now-self.refusal_times.get(code,-1000)<1:return
        self.refusal_times[code]=now
        try:
            with self.tokens.db:self.tokens.audit(self.utc(),'refused.'+code)
        except Exception:pass
    def expire(self):
        now=self.clock()
        for k,v in list(self.messages.items()):
            if v['expires']<=now:del self.messages[k];self.seq+=1
        self.idempotency={k:v for k,v in self.idempotency.items()if v['expires']>now}
        self.sessions={k:v for k,v in self.sessions.items()if now-v['seen']<900 and now-v['created']<28800}
        self.buckets={k:v for k,v in self.buckets.items()if now-v[1]<600}
    async def password(self,password):
        need(isinstance(password,str) and 0<len(password.encode())<=256 and not any(c in password for c in '\x00\n\r'),401,'login_failed')
        try:epoch=await asyncio.wait_for(self.auth.check(password),12)
        except Exception:raise Refused(503,'authentication_unavailable') from None
        need(epoch is not None,401,'login_failed');return epoch
    async def owner(self,request,mutation=False):
        self.expire();token=request.cookies.get(COOKIE,'');row=self.sessions.get(hashed(token))if len(token)==43 else None
        need(row is not None,401,'owner_login_required')
        try:epoch=await asyncio.wait_for(self.auth.check(),12)
        except Exception:raise Refused(503,'authentication_unavailable') from None
        need(self.sessions.get(hashed(token)) is row,401,'owner_session_expired')
        if epoch is None or epoch!=row['epoch']:
            self.sessions.pop(hashed(token),None);raise Refused(401,'owner_session_expired')
        if mutation:need(request.headers.get('Origin')==request.app[ORIGIN] and secrets.compare_digest(hashed(request.headers.get('X-CSRF-Token','')),row['csrf']),403,'csrf_required')
        row['seen']=self.clock();return row
    def agent(self,request,scope):
        self.expire()
        need(not request.headers.get('Origin') and not request.headers.get('Cookie'),403,'agent_credentials_only')
        token=request.headers.get('Authorization','');need(token.startswith('Bearer '),401,'key_required')
        row=self.tokens.lookup(token[7:],self.utc());need(row is not None,401,'key_invalid_or_expired')
        self.rate('key:'+row['id']);need(scope in row['scopes'],403,'scope_required')
        with self.tokens.db:self.tokens.db.execute('UPDATE keys SET last_used=? WHERE id=?',(self.utc(),row['id']))
        return row
    def frame(self):
        self.expire();return {'schema':1,'generation':self.generation,'seq':self.seq,'entries':[
            {'publisher':r['publisher'],'revision':r['revision'],'remaining_ms':max(1,int((r['expires']-self.clock())*1000)),
             'message':r['message']}for r in self.messages.values()]}
    def dismiss(self,publisher,id,revision):
        k=(publisher,id);row=self.messages.get(k)
        if row and row['revision']==revision:
            with self.tokens.db:self.tokens.audit(self.utc(),'display.dismiss',publisher)
            del self.messages[k];self.seq+=1
    def action(self,client,key,operation,payload):
        need(identifier(key),400,'idempotency_key_required');cache=(client,key);fingerprint=hashed(canonical([operation,payload]))
        old=self.idempotency.get(cache)
        if old:
            need(old['fingerprint']==fingerprint,409,'idempotency_conflict');return old['response']
        need(len(self.idempotency)<512,429,'idempotency_limit')
        before_messages=self.messages.copy();before_revisions=self.revisions.copy();before_seq=self.seq
        if operation in ('show','notify'):
            value=display(payload)
            if operation=='notify':need(value['type']=='notify',400,'notify_type_required')
            k=(client,value['id']);old=self.messages.get(k)
            need(not old or value['replace'],409,'replace_required')
            need(old or len(self.messages)<16 and sum(r['publisher']==client for r in self.messages.values())<8,409,'display_limit')
            need(k in self.revisions or len(self.revisions)<4096,429,'revision_limit_restart_required')
            rev=self.revisions.get(k,0)+1;self.revisions[k]=rev
            self.messages[k]={'publisher':client,'revision':rev,'expires':self.clock()+value['ttl_s'],'message':value}
            response={'schema':1,'id':value['id'],'revision':rev,'status':'accepted','ttl_s':value['ttl_s'],'placement':value['placement']}
        elif operation=='clear':
            need(payload=={},400,'clear_fields');self.messages={k:r for k,r in self.messages.items()if k[0]!=client}
            response={'schema':1,'status':'cleared'}
        else:raise Refused(404,'route_not_found')
        self.seq+=1
        try:
            with self.tokens.db:self.tokens.audit(self.utc(),'display.'+operation,client)
        except Exception:
            self.messages=before_messages;self.revisions=before_revisions;self.seq=before_seq;raise
        self.idempotency[cache]={'fingerprint':fingerprint,'response':response,'expires':self.clock()+3600}
        return response

async def body(request):
    need(request.content_type=='application/json' and not request.headers.get('Content-Encoding'),415,'json_required')
    async with asyncio.timeout(5):return parse(await request.read())

def create_app(control,*,origin,networks):
    parsed=urlsplit(origin);need(parsed.scheme=='https' and parsed.hostname and not parsed.path and not parsed.username,400,'https_origin_required')
    nets=[ipaddress.ip_network(n)for n in networks]
    @web.middleware
    async def boundary(request,handler):
        try:
            peer=request.transport.get_extra_info('peername');ip=ipaddress.ip_address(peer[0])
            allowed=(ip.is_loopback or ip in ipaddress.ip_network('10.0.0.0/8') or ip in ipaddress.ip_network('172.16.0.0/12') or ip in ipaddress.ip_network('192.168.0.0/16') or ip in ipaddress.ip_network('169.254.0.0/16') or ip in ipaddress.ip_network('fc00::/7') or ip in ipaddress.ip_network('fe80::/10'))
            need(allowed and any(ip in n for n in nets),403,'lan_peer_required')
            need(len(request.headers.getall('Host',[]))==1 and request.headers.get('Host')==parsed.netloc,403,'host_refused')
            need(not any(k in request.headers for k in ('Forwarded','X-Forwarded-For','X-Forwarded-Host')),403,'proxy_headers_refused')
            control.rate('peer:'+str(ip),120,60)
            response=await handler(request)
        except Refused as exc:
            control.refusal(exc.code);response=web.json_response({'error':exc.code},status=exc.status)
        except (asyncio.TimeoutError,TimeoutError):response=web.json_response({'error':'request_timed_out'},status=408)
        except web.HTTPException as exc:response=web.json_response({'error':'route_not_found' if exc.status==404 else 'http_refused'},status=exc.status)
        except Exception:response=web.json_response({'error':'operation_unavailable'},status=503)
        response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
            'Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            'Permissions-Policy':'camera=(), microphone=(), geolocation=()'})
        return response
    app=web.Application(middlewares=[boundary],client_max_size=65536);app[ORIGIN]=origin
    async def login(request):
        need(request.headers.get('Origin')==origin,403,'origin_required');control.rate('login',10,300)
        value=await body(request);need(set(value)=={'password'},400,'login_fields');epoch=await control.password(value['password'])
        control.expire();previous=request.cookies.get(COOKIE,'')
        if len(previous)==43:control.sessions.pop(hashed(previous),None)
        need(len(control.sessions)<16,429,'session_limit')
        token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32);now=control.clock()
        control.sessions[hashed(token)]={'epoch':epoch,'csrf':hashed(csrf),'created':now,'seen':now}
        with control.tokens.db:control.tokens.audit(control.utc(),'owner.login')
        response=web.json_response({'csrf':csrf});response.set_cookie(COOKIE,token,secure=True,httponly=True,samesite='Strict',path='/');return response
    async def owner_state(request):
        await control.owner(request)
        revision,value=control.tokens.db.execute('SELECT revision,value FROM settings WHERE id=1').fetchone()
        return web.json_response({'keys':control.tokens.listing(),'revision':revision,'settings':json.loads(value),
                                  'api_url':origin+'/v1','certificate_sha256':getattr(control,'certificate_sha256',None),'capabilities':{'updates':False,'apps':False,'media':False,'audio':False}})
    async def logout(request):
        await control.owner(request,True);control.sessions.pop(hashed(request.cookies[COOKIE]),None)
        response=web.json_response({'status':'logged_out'});response.del_cookie(COOKIE,path='/',secure=True,httponly=True,samesite='Strict');return response
    async def create_key(request):
        owner=await control.owner(request,True);control.rate('reauth',10,300);value=await body(request)
        need(set(value)=={'name','scopes','expires_at','password'},400,'key_fields')
        need(await control.password(value['password'])==owner['epoch'],401,'owner_session_expired')
        need(control.sessions.get(hashed(request.cookies.get(COOKIE,''))) is owner,401,'owner_session_expired')
        row=control.tokens.create(value['name'],value['scopes'],value['expires_at'],control.utc());return web.json_response(row,status=201)
    async def revoke_key(request):
        owner=await control.owner(request,True);control.rate('reauth',10,300);value=await body(request)
        need(set(value)=={'password'} and identifier(request.match_info['id']),400,'revoke_fields')
        need(await control.password(value['password'])==owner['epoch'],401,'owner_session_expired')
        need(control.sessions.get(hashed(request.cookies.get(COOKIE,''))) is owner,401,'owner_session_expired');key=request.match_info['id']
        now=control.utc()
        with control.tokens.db:
            control.tokens.db.execute('DELETE FROM keys WHERE id=?',(key,));control.tokens.audit(now,'key.revoked',key)
        control.messages={k:r for k,r in control.messages.items()if k[0]!=key};control.seq+=1
        return web.json_response({'status':'revoked'})
    async def settings(request):
        await control.owner(request,True);value=await body(request)
        need(set(value)=={'revision','settings'} and type(value['revision'])is int,400,'settings_fields')
        s=value['settings'];need(isinstance(s,dict)and {'units','idleSleepSec'}<=set(s) and set(s)<={'units','idleSleepSec','textScale'}and s['units']in ('F','C')and type(s['idleSleepSec'])is int and 10<=s['idleSleepSec']<=3600,400,'settings_invalid')
        scale=s.get('textScale',1)
        need(type(scale)in (int,float) and scale in (.85,1,1.25,1.5),400,'text_scale_invalid');s['textScale']=scale
        now=control.utc()
        with control.tokens.db:
            row=control.tokens.db.execute('UPDATE settings SET revision=revision+1,value=? WHERE id=1 AND revision=?',(canonical(s),value['revision']))
            need(row.rowcount==1,409,'settings_revision_changed');control.tokens.audit(now,'settings.saved')
        return web.json_response({'revision':value['revision']+1})
    async def show(request):
        client=control.agent(request,'cards:write');value=await body(request)
        result=control.action(client['id'],request.headers.get('Idempotency-Key'),request.path.rsplit('/',1)[-1],value)
        return web.json_response(result,status=200 if request.path.endswith('/clear')else 201)
    async def delete(request):
        client=control.agent(request,'cards:write');id=request.match_info['id'];need(identifier(id),400,'id_invalid')
        with control.tokens.db:control.tokens.audit(control.utc(),'display.delete',client['id'])
        control.messages.pop((client['id'],id),None);control.seq+=1;return web.json_response({'status':'cleared'})
    async def state(request):
        key=control.agent(request,'state:read')
        with control.tokens.db:control.tokens.audit(control.utc(),'state.read',key['id'])
        return web.json_response({'schema':1,'capabilities':{'display':True,'placements':['toast','card','half','stage'],'assets':False,'media':False,'audio':False},'status':'connected'if control.face_seen is not None and control.clock()-control.face_seen<5 else 'kiosk_unavailable'})
    async def static(request):
        name={'/':'index.html','/owner.js':'owner.js','/owner.css':'owner.css','/qrcode.js':'qrcode.js'}.get(request.path)
        need(name is not None,404,'route_not_found')
        return web.Response(body=Path(__file__).with_name('site').joinpath(name).read_bytes(),content_type={'index.html':'text/html','owner.js':'text/javascript','owner.css':'text/css','qrcode.js':'text/javascript'}[name])
    app.router.add_get('/',static);app.router.add_get('/owner.js',static);app.router.add_get('/owner.css',static);app.router.add_get('/qrcode.js',static)
    app.router.add_post('/owner/login',login);app.router.add_post('/owner/logout',logout);app.router.add_get('/owner/state',owner_state)
    app.router.add_post('/owner/keys',create_key);app.router.add_delete('/owner/keys/{id}',revoke_key);app.router.add_put('/owner/settings',settings)
    for path in ('show','notify','clear'):app.router.add_post('/v1/'+path,show)
    app.router.add_delete('/v1/show/{id}',delete);app.router.add_get('/v1/state',state)
    return app

def create_kiosk_app(control,*,uid):
    """Separate Unix listener. Kernel credentials, never network headers, grant access."""
    @web.middleware
    async def peer(request,handler):
        try:
            sock=request.transport.get_extra_info('socket')
            credentials=struct.unpack('3i',sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            need(credentials[1]==uid,403,'kiosk_peer_required')
            return await handler(request)
        except Refused as exc:return web.json_response({'error':exc.code},status=exc.status)
    app=web.Application(middlewares=[peer],client_max_size=4096)
    async def feed(request):
        control.face_seen=control.clock()
        revision,value=control.tokens.db.execute('SELECT revision,value FROM settings WHERE id=1').fetchone()
        return web.json_response({'display':control.frame(),'settings':json.loads(value),'revision':revision},headers={'Cache-Control':'no-store'})
    async def dismiss(request):
        value=await body(request)
        need(set(value)=={'publisher','id','revision'}and identifier(value['publisher'])and identifier(value['id'])and type(value['revision'])is int,400,'dismiss_invalid')
        control.dismiss(value['publisher'],value['id'],value['revision']);return web.json_response({'status':'dismissed'})
    app.router.add_get('/display',feed);app.router.add_post('/dismiss',dismiss)
    return app

class PamClient:
    def __init__(self,path):self.path=path
    async def check(self,password=None):
        reader,writer=await asyncio.open_unix_connection(self.path,limit=4096)
        try:
            peer=writer.get_extra_info('socket').getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12)
            need(struct.unpack('3i',peer)[1]==0,503,'auth_peer_not_root')
            writer.write((b'E\n'if password is None else b'A'+password.encode()+b'\n'));await writer.drain()
            raw=await reader.readline();need(len(raw)<=4096,503,'auth_reply_invalid');value=json.loads(raw)
            return value.get('epoch')if value.get('ok')is True else None
        finally:writer.close();await writer.wait_closed()

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',required=True);args=p.parse_args()
    need(os.geteuid()!=0,503,'web_process_must_be_unprivileged')
    cfg=parse(trusted_file(args.config,root_only=True));need(set(cfg)=={'bind','port','origin','networks','state','cert','key','auth_socket','kiosk_socket'},400,'config_fields')
    need(type(cfg['port'])is int and 1024<=cfg['port']<=65535 and isinstance(cfg['networks'],list) and 1<=len(cfg['networks'])<=16,400,'port_or_networks_invalid')
    addr=ipaddress.ip_address(cfg['bind']);need(addr.is_private and not addr.is_unspecified and not addr.is_multicast,400,'explicit_lan_bind_required')
    trusted_file(cfg['cert']);trusted_file(cfg['key'],private=True)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.minimum_version=ssl.TLSVersion.TLSv1_2;ctx.load_cert_chain(cfg['cert'],cfg['key'])
    control=Control(Path(cfg['state']),auth=PamClient(cfg['auth_socket']))
    need(time.time()>=1767225600,503,'trusted_clock_required')
    cert=ssl.PEM_cert_to_DER_cert(trusted_file(cfg['cert']).decode('ascii'))
    control.certificate_sha256=hashlib.sha256(cert).hexdigest()
    async def run():
        mirror=pwd.getpwnam('mirror')
        app=create_app(control,origin=cfg['origin'],networks=cfg['networks'])
        runner=web.AppRunner(app,access_log=None,max_line_size=2048,max_field_size=4096,max_headers=32,keepalive_timeout=10)
        local=web.AppRunner(create_kiosk_app(control,uid=mirror.pw_uid),access_log=None)
        await runner.setup();await local.setup()
        path=Path(cfg['kiosk_socket'])
        need(not path.exists() and not path.is_symlink(),503,'kiosk_socket_already_exists')
        try:
            await web.UnixSite(local,str(path)).start();os.chmod(path,0o660)
            await web.TCPSite(runner,str(addr),cfg['port'],ssl_context=ctx,shutdown_timeout=5).start()
            stop=asyncio.Event()
            for sig in (signal.SIGTERM,signal.SIGINT):asyncio.get_running_loop().add_signal_handler(sig,stop.set)
            await stop.wait()
        finally:
            await runner.cleanup();await local.cleanup()
            if path.exists() and stat.S_ISSOCK(path.lstat().st_mode):path.unlink()
    try:asyncio.run(run())
    finally:control.close()
if __name__=='__main__':main()
