#!/usr/bin/python3
"""One fixed-op root helper request. Only authenticated owner settings operations carry
bounded channel/public-key/private-CA data; root validates all fields. No caller
chooses a command, unit, filesystem path or signature namespace. Root decides admission.
"""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import signal
import socket
import struct
spec=importlib.util.spec_from_file_location('owner_update_policy',Path(__file__).with_name('updates_policy.py'));P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
def peer_allowed(actual,expected):return actual==expected
def decode(raw):
 P.S.require(raw.endswith(b'\n')and raw.count(b'\n')==1,'update_request_invalid');value=P.S.parse(raw,32768)
 P.request(value)
 P.S.require(value['op']in P.SETTINGS_OPS or len(raw)<=1024,'update_request_invalid');return value
def main():
 signal.alarm(40);conn=socket.socket(fileno=os.dup(0));conn.settimeout(5)
 try:
  _,uid,_=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12));P.S.require(peer_allowed(uid,pwd.getpwnam('lumenos-control').pw_uid),'update_peer_refused');raw=b''
  while b'\n'not in raw and len(raw)<=32768:
   chunk=conn.recv(32769-len(raw))
   if not chunk:break
   raw+=chunk
  reply={'ok':True,'result':P.Controller().dispatch(decode(raw))}
 except (P.UpdateError,OSError,KeyError,TimeoutError)as exc:reply={'ok':False,'error':str(exc)if isinstance(exc,P.UpdateError)else 'update_unavailable'}
 try:conn.sendall((json.dumps(reply,separators=(',',':'))+'\n').encode())
 finally:conn.close()
if __name__=='__main__':main()
