#!/usr/bin/python3
"""One bounded owner privacy request from the dedicated web UID, never an agent."""
import importlib.util,json,os,pwd,signal,socket,struct,time
from pathlib import Path
s=importlib.util.spec_from_file_location('privacy_native',Path(__file__).with_name('privacy_policy.py'));P=importlib.util.module_from_spec(s);s.loader.exec_module(P)
def decode(raw):
 P.S.require(raw.endswith(b'\n')and raw.count(b'\n')==1,'privacy_fields_invalid');v=P.S.parse(raw)
 P.S.require(type(v)is dict,'privacy_fields_invalid');op=v.get('op')
 P.S.require(set(v)==({'op'}if op=='status'else {'op','sensor','allowed'}if op=='set'else {'op','percent'}if op=='gain'else {'op'}if op=='meter'else set()),'privacy_fields_invalid')
 P.S.require(op in ('status','set','gain','meter'),'privacy_fields_invalid');return v
def main():
 signal.alarm(110);conn=socket.socket(fileno=os.dup(0));deadline=time.monotonic()+5;raw=b''
 try:
  uid=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1];P.S.require(uid==pwd.getpwnam('lumenos-control').pw_uid,'privacy_peer_refused')
  while b'\n'not in raw and len(raw)<=4096:
   left=deadline-time.monotonic();P.S.require(left>0,'privacy_unavailable');conn.settimeout(left);chunk=conn.recv(4097-len(raw))
   if not chunk:break
   raw+=chunk
  v=decode(raw);c=P.Controller(P.S.load_registry());op=v['op'];result=c.status()if op=='status'else c.set(v['sensor'],v['allowed'])if op=='set'else c.set_gain(v['percent'])if op=='gain'else c.start_meter();reply={'ok':True,'privacy':result}
 except (P.S.ServiceError,OSError,KeyError,TimeoutError):
  import sys
  exc=sys.exc_info()[1];reply={'ok':False,'error':str(exc)if isinstance(exc,P.S.ServiceError)else 'privacy_unavailable'}
 try:conn.settimeout(2);conn.sendall((json.dumps(reply,separators=(',',':'))+'\n').encode())
 finally:conn.close()
if __name__=='__main__':main()
