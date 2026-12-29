"""Private-config HTTPS adapter for fixed Mirror MCP operations only.

No redirects, proxy environment, URL/token tool arguments or plaintext fallback.
Uses Python's standard verified TLS implementation, with explicitly supplied trust.
"""
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import ssl
import stat
from urllib.parse import urlsplit


class Refused(Exception):pass


def need(ok,code):
    if not ok:raise Refused(code)


def strict_json(raw):
    def pairs(rows):
        result={}
        for k,v in rows:
            need(k not in result,'duplicate_json_key');result[k]=v
        return result
    def constant(_):raise Refused('nonfinite_json')
    try:value=json.loads(raw,object_pairs_hook=pairs,parse_constant=constant)
    except (ValueError,UnicodeError,RecursionError):raise Refused('invalid_json') from None
    def check(v,n=0):
        need(n<=12,'json_too_deep')
        if isinstance(v,float):need(math.isfinite(v),'nonfinite_json')
        if isinstance(v,dict):
            for item in v.values():check(item,n+1)
        elif isinstance(v,list):
            for item in v:check(item,n+1)
    check(value);need(isinstance(value,dict),'json_object_required')
    return value


def read_file(path,limit,private):
    need(isinstance(path,(str,Path)) and Path(path).is_absolute(),'absolute_file_required')
    try:
        fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            info=os.fstat(fd);mode=stat.S_IMODE(info.st_mode)
            owners=(os.getuid(),) if private else (0,os.getuid())
            need(stat.S_ISREG(info.st_mode) and info.st_uid in owners and info.st_nlink==1
                 and 0<info.st_size<=limit and (mode==0o600 if private else mode&0o022==0),'unsafe_file')
            chunks=[];size=0
            while size<=limit:
                chunk=os.read(fd,min(16384,limit+1-size))
                if not chunk:break
                chunks.append(chunk);size+=len(chunk)
            after=os.fstat(fd)
            identity=lambda s:(s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
            need(size==info.st_size and size<=limit and identity(info)==identity(after),'file_changed')
            return b''.join(chunks)
        finally:os.close(fd)
    except OSError:raise Refused('file_unavailable') from None


def allowed_peer(address,allow_loopback):
    try:address=ipaddress.ip_address(address.split('%',1)[0])
    except ValueError:return False
    if address.is_loopback:return allow_loopback
    # Explicit LAN ranges; is_private also includes other non-LAN special ranges.
    ranges=('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','169.254.0.0/16','fc00::/7','fe80::/10')
    return any(address in ipaddress.ip_network(r) for r in ranges)


def route(method,path):
    if method=='GET':return path=='/v1/state' or bool(re.fullmatch(r'/v1/requests\?wait=(?:[0-9]|1[0-9]|2[0-5])',path))
    if method=='DELETE':return bool(re.fullmatch(r'/v1/(?:cards|show)/[A-Za-z0-9_-]{1,64}',path))
    if method=='POST':return path in ('/v1/cards','/v1/show','/v1/notify','/v1/clear') or bool(re.fullmatch(r'/v1/requests/[A-Za-z0-9_-]{1,64}/(?:answer|lease)',path))
    return False


class Client:
    def __init__(self,base_url,token,ca_pem,*,allow_loopback=False,
                 connection_factory=http.client.HTTPSConnection,context_factory=ssl.create_default_context):
        need(isinstance(base_url,str),'invalid_base_url')
        try:base=urlsplit(base_url);port=base.port or 443
        except (ValueError,TypeError):raise Refused('invalid_base_url') from None
        need(base.scheme=='https' and base.hostname is not None and base.username is None
             and base.password is None and base.path in ('','/') and not base.query and not base.fragment
             and not any(ord(c)<33 or ord(c)==127 for c in base_url),'invalid_base_url')
        need(isinstance(token,str) and re.fullmatch('[A-Za-z0-9_-]{43}',token) is not None,'invalid_token_file')
        try:self.context=context_factory(cadata=ca_pem)
        except (ValueError,ssl.SSLError):raise Refused('invalid_trust_file') from None
        self.host,self.port,self.token=base.hostname,port,token
        self.allow_loopback,self.connection_factory=allow_loopback,connection_factory

    @classmethod
    def from_config(cls,path,**kwargs):
        config=strict_json(read_file(path,4096,True))
        required={'schema','base_url','token_file','ca_file'}
        need(required<=set(config) and set(config)<=required|{'allow_loopback'}
             and type(config['schema']) is int and config['schema']==1
             and type(config.get('allow_loopback',False)) is bool,'invalid_config')
        try:
            token=read_file(config['token_file'],256,True).decode('ascii').strip()
            pem=read_file(config['ca_file'],65536,False).decode('ascii')
        except UnicodeError:raise Refused('invalid_config_encoding') from None
        return cls(config['base_url'],token,pem,allow_loopback=config.get('allow_loopback',False),**kwargs)

    def request(self,method,path,body=None,key=None,timeout=None):
        # timeout= can only shorten the per-operation socket timeout (connect, each send/recv);
        # it is not a hard bound on the whole exchange.
        need(isinstance(path,str) and route(method,path),'operation_not_allowed')
        need(timeout is None or isinstance(timeout,(int,float)) and not isinstance(timeout,bool)
             and math.isfinite(timeout) and timeout>0,'invalid_timeout')
        need(key is None or isinstance(key,str) and re.fullmatch('[A-Za-z0-9_-]{1,64}',key),'invalid_idempotency_key')
        try:payload=None if body is None else json.dumps(body,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
        except (ValueError,UnicodeError,TypeError):raise Refused('invalid_request_body') from None
        need(payload is None or len(payload)<=(65536 if path=='/v1/show' else 16384),'request_too_large')
        limit=30 if path.startswith('/v1/requests?') else 10
        connection=self.connection_factory(self.host,self.port,context=self.context,timeout=min(limit,timeout) if timeout is not None else limit)
        try:
            connection.connect()
            need(allowed_peer(connection.sock.getpeername()[0],self.allow_loopback),'non_lan_peer')
            headers={'Authorization':'Bearer '+self.token,'Accept':'application/json'}
            if payload is not None:headers['Content-Type']='application/json'
            if key is not None:headers['Idempotency-Key']=key
            connection.request(method,path,body=payload,headers=headers)
            response=connection.getresponse()
            need(200<=response.status<300,'http_status_'+str(response.status))
            if response.status==204:return {'schema':1,'status':'empty'}
            need(response.getheader('Content-Type','').split(';',1)[0].strip().lower()=='application/json','invalid_response_type')
            raw=response.read(65537);need(0<len(raw)<=65536,'response_too_large')
            return strict_json(raw)
        except ssl.SSLCertVerificationError:raise Refused('tls_verification_failed') from None
        except (OSError,http.client.HTTPException):raise Refused('mirror_connection_failed') from None
        finally:connection.close()
