#!/usr/bin/python3
"""Offline per-unit TLS provisioning, explicit NEW output only. Never overwrites.
Run after trusted time is established; installer must convey the fingerprint via
its authenticated first-boot channel. Does not install/start anything.
"""
import argparse
from datetime import datetime,timezone
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess

def provision(output,hostname,ip):
    if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?',hostname)or '..'in hostname:raise ValueError('hostname invalid')
    ip=ipaddress.ip_address(ip)
    if not ip.is_private or ip.is_unspecified or ip.is_multicast:raise ValueError('explicit LAN address required')
    if datetime.now(timezone.utc).year<2026:raise ValueError('trusted clock required before creating a certificate')
    output=Path(output);output.mkdir(mode=0o700)
    try:
        subprocess.run(['/usr/bin/openssl','req','-x509','-newkey','rsa:3072','-sha256','-nodes','-keyout',str(output/'key.pem'),'-out',str(output/'cert.pem'),'-days','3650','-subj','/CN='+hostname,'-addext','subjectAltName=DNS:'+hostname+',IP:'+str(ip)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env={'PATH':'/usr/bin:/bin','LANG':'C'})
        os.chmod(output/'key.pem',0o600);os.chmod(output/'cert.pem',0o644)
        for name in ('key.pem','cert.pem'):
            with (output/name).open('rb')as f:os.fsync(f.fileno())
        for path in (output,output.parent):
            fd=os.open(path,os.O_DIRECTORY|os.O_RDONLY)
            try:os.fsync(fd)
            finally:os.close(fd)
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert((output/'cert.pem').read_text())).hexdigest()
    except BaseException:shutil.rmtree(output);raise
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);p.add_argument('--hostname',required=True);p.add_argument('--ip',required=True);a=p.parse_args()
    print('Certificate SHA-256: '+provision(a.output,a.hostname,a.ip))
