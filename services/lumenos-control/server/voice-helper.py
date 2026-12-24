#!/usr/bin/python3
"""One bounded owner Voice settings request from the control web UID, never an agent.
Fixed operations only: status, or configure the wake-word config/credential/network drop-in.
Starting and stopping the service stays with lumenos-service-control (registered "wakeword")."""
import importlib.util,json,os,pwd,signal,socket,struct,sys,time
from pathlib import Path
s=importlib.util.spec_from_file_location('voice_native',Path(__file__).with_name('voice_policy.py'));V=importlib.util.module_from_spec(s);s.loader.exec_module(V)
def decode(raw):
 V.require(raw.endswith(b'\n')and raw.count(b'\n')==1,'voice_fields_invalid');v=V.S.parse(raw,4096)
 V.require(type(v)is dict and v.get('op')in ('status','configure'),'voice_fields_invalid')
 V.require(set(v)=={'op'}if v['op']=='status'else {'op','settings'}<=set(v)<={'op','settings','token','clear_token'},'voice_fields_invalid');return v
def main():
 signal.alarm(50);conn=socket.socket(fileno=os.dup(0));deadline=time.monotonic()+5;raw=b''
 try:
  uid=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1];V.require(uid==pwd.getpwnam('lumenos-control').pw_uid,'voice_peer_refused')
  while b'\n'not in raw and len(raw)<=4096:
   left=deadline-time.monotonic();V.require(left>0,'voice_unavailable');conn.settimeout(left);chunk=conn.recv(4097-len(raw))
   if not chunk:break
   raw+=chunk
  v=decode(raw);store=V.Store();op=v.pop('op');reply={'ok':True,'voice':store.status()if op=='status'else store.configure(v)}
 except (V.ServiceError,OSError,KeyError,TimeoutError):
  exc=sys.exc_info()[1];reply={'ok':False,'error':str(exc)if isinstance(exc,V.ServiceError)else 'voice_unavailable'}
 try:conn.settimeout(2);conn.sendall((json.dumps(reply,separators=(',',':'))+'\n').encode())
 finally:conn.close()
if __name__=='__main__':main()
