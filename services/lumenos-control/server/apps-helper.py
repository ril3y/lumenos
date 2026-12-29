#!/usr/bin/python3
"""One bounded owner Apps request from the control web UID, never an agent.
Fixed operations only (status, store.refresh, store.install, consent, revoke, uninstall,
check, act, media_file). Apps and media are named by id; nothing names a path, URL or unit."""
import importlib.util,json,os,pwd,signal,socket,struct,sys,time
from pathlib import Path
s=importlib.util.spec_from_file_location('lumenos_apps_store',Path(__file__).with_name('apps_store.py'));A=sys.modules.get('lumenos_apps_store')or importlib.util.module_from_spec(s)
if 'lumenos_apps_store'not in sys.modules:sys.modules['lumenos_apps_store']=A;s.loader.exec_module(A)
need=A.need
OPS={'status':set(),'store.refresh':set(),'store.install':{'id'},'consent':{'id','grant_revision'},'revoke':{'id'},'uninstall':{'id'},
     'check':{'id','verb','args'},'act':{'id','verb','args','request_id'},'media_file':{'id','media','part'}}
def decode(raw):
 need(raw.endswith(b'\n')and raw.count(b'\n')==1,'apps_request_invalid');v=A.P.strict_json(raw[:-1],4096)
 need(v.get('op')in OPS and set(v)=={'op'}|OPS[v['op']],'apps_request_invalid')
 need('request_id'not in v or type(v['request_id'])is str and 0<len(v['request_id'])<=64 and v['request_id'].isascii(),'apps_request_invalid')
 return v
def run(store,v):
 op=v['op']
 if op=='status':return store.status()
 if op=='store.refresh':store.refresh();return store.status()
 if op=='store.install':return {'install':store.install(v['id'])}
 if op=='consent':return {'install':store.consent(v['id'],v['grant_revision'])}
 if op=='revoke':return {'install':store.revoke(v['id'])}
 if op=='uninstall':return store.uninstall(v['id'])
 if op=='check':return {'action':store.check(v['id'],v['verb'],v['args'])}
 if op=='act':return {'action':store.act(v['id'],v['verb'],v['args'],v['request_id'])}
 kind,path=store.media_file(v['id'],v['media'],v['part']);return {'type':kind,'path':str(path)}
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
