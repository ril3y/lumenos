#!/usr/bin/python3
"""One bounded owner Apps request from the control web UID, never an agent.
Fixed operations only (status, store.refresh, store.install, consent, revoke, uninstall,
prepare, commit, stop, renew, media_file), serialized by one flock. Downloads and package
admission run outside the lock (their publication re-checks under it), so a stop or a lease
renewal never queues behind the network. Apps and media are named by id; nothing names a
path, URL or unit."""
import importlib.util,json,os,pwd,signal,socket,struct,sys,time
from pathlib import Path
s=importlib.util.spec_from_file_location('lumenos_apps_store',Path(__file__).with_name('apps_store.py'));A=sys.modules.get('lumenos_apps_store')or importlib.util.module_from_spec(s)
if 'lumenos_apps_store'not in sys.modules:sys.modules['lumenos_apps_store']=A;s.loader.exec_module(A)
need=A.need
OPS={'status':set(),'store.refresh':set(),'store.install':{'id'},'consent':{'id','grant_revision'},'revoke':{'id'},'uninstall':{'id'},
     'prepare':{'id','args','session'},'commit':{'id','token','session'},'stop':{'id'},'renew':{'id','run'},'media_file':{'id','media','part'}}
OPTIONAL={'stop':{'run'},'consent':{'approved','wording'}}
SHARED={'status','media_file','prepare','renew'}
def decode(raw):
 need(raw.endswith(b'\n')and raw.count(b'\n')==1,'apps_request_invalid');v=A.P.strict_json(raw[:-1],4096)
 need(v.get('op')in OPS and {'op'}|OPS[v['op']]<=set(v)<={'op'}|OPS[v['op']]|OPTIONAL.get(v['op'],set()),'apps_request_invalid')
 return v
def run(store,v):
 if v['op']=='store.refresh':
  fetched=store.refresh_fetch()
  with store.locked(True):store.refresh_commit(fetched)
  with store.locked(False):return store.status()
 if v['op']=='store.install':
  fetched=store.install_fetch(v['id'])
  if 'id' in fetched:return {'install':fetched}
  with store.locked(True):return {'install':store.install_commit(v['id'],fetched)}
 with store.locked(v['op']not in SHARED):return _run(store,v)
def _run(store,v):
 op=v['op']
 if op=='status':return store.status()
 if op=='consent':return {'install':store.consent(v['id'],v['grant_revision'],v.get('approved',[]),v.get('wording'))}
 if op=='revoke':return {'install':store.revoke(v['id'])}
 if op=='uninstall':return store.uninstall(v['id'])
 if op=='prepare':return {'action':store.prepare(v['id'],v['args'],v['session'])}
 if op=='commit':return {'action':store.commit(v['id'],v['token'],v['session'])}
 if op=='stop':return {'action':store.stop(v['id'],v.get('run'))}
 if op=='renew':return store.renew(v['id'],v['run'])
 kind,path,digest=store.media_file(v['id'],v['media'],v['part']);return {'type':kind,'path':str(path),'sha256':digest}
def main():
 signal.alarm(280);conn=socket.socket(fileno=os.dup(0));deadline=time.monotonic()+5;raw=b''
 try:
  uid=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1];need(uid==pwd.getpwnam('lumenos-control').pw_uid,'apps_peer_refused')
  while b'\n'not in raw and len(raw)<=4096:
   left=deadline-time.monotonic();need(left>0,'apps_unavailable');conn.settimeout(left);chunk=conn.recv(4097-len(raw))
   if not chunk:break
   raw+=chunk
  reply={'ok':True,**run(A.Store(),decode(raw))}
 except (A.PackageError,OSError,KeyError,ValueError,TimeoutError):
  exc=sys.exc_info()[1];reply={'ok':False,'error':str(exc)if isinstance(exc,A.PackageError)else 'apps_unavailable'}
 try:conn.settimeout(2);conn.sendall((json.dumps(reply,separators=(',',':'))+'\n').encode())
 finally:conn.close()
if __name__=='__main__':main()
