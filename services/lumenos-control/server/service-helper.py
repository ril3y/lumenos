#!/usr/bin/python3
"""Socket-activated, root-side allowlisted service controller. One request per process."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import signal
import socket
import struct
import sys

spec=importlib.util.spec_from_file_location('service_policy',Path(__file__).with_name('service_policy.py'));P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
def peer_allowed(actual,expected):return actual==expected

def decode(raw):
    P.require(raw.endswith(b'\n')and raw.count(b'\n')==1,'service_json_invalid');value=P.parse(raw)
    P.require(isinstance(value,dict)and (value in ({'op':'snapshot'},{'op':'display-settings'})or set(value)=={'op','seconds','expected'}and value['op']=='set-idle'or set(value)in ({'op','id'},{'op','id','policy'},{'op','id','mode','policy'})),'service_fields_invalid');return value

def main():
    signal.alarm(45)
    conn=socket.socket(fileno=os.dup(0));conn.settimeout(5)
    try:
        _,uid,_=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12));P.require(peer_allowed(uid,pwd.getpwnam('lumenos-control').pw_uid),'service_peer_refused')
        raw=b''
        while b'\n'not in raw and len(raw)<=4096:
            chunk=conn.recv(4097-len(raw))
            if not chunk:break
            raw+=chunk
        value=decode(raw);registry=P.load_registry();result=P.Manager(registry).dispatch(value);reply={'ok':True,('services'if value['op']=='snapshot'else 'display'if value['op']in ('display-settings','set-idle')else 'service'):result}
    except (P.ServiceError,OSError,KeyError,TimeoutError)as exc:
        reply={'ok':False,'error':str(exc)if isinstance(exc,P.ServiceError)else 'service_unavailable'}
    try:conn.sendall((json.dumps(reply,separators=(',',':'))+'\n').encode())
    finally:conn.close()
if __name__=='__main__':main()
