#!/usr/bin/python3
"""Provision the owner endpoint after critical firstboot, LAN and clock readiness.

Root, timer-driven, no camera/microphone/PAM calls. Preserve existing configuration
and TLS identity. The initial explicit IPv4 address needs a DHCP reservation;
address changes never silently replace owner pins. Public discovery data is not
an authentication credential.
"""
import fcntl
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import ssl
import stat
import subprocess
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parent))
import config_policy as C
import service_policy as S

MAX=65536
MAX_ATTEMPTS=5

def require(ok,message):
    if not ok:raise ValueError(message)

def directory(path,owner,check=True):
    if check:return S.directory(path,owner)
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    s=os.fstat(fd)
    if s.st_uid!=owner or s.st_mode&0o022:os.close(fd);raise ValueError('bootstrap directory untrusted')
    return fd

def ordinary(path,owners,private=False):
    fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        s=os.fstat(fd)
        require(stat.S_ISREG(s.st_mode)and s.st_uid in owners and s.st_nlink==1 and 0<s.st_size<=MAX and not s.st_mode&(0o077 if private else 0o022),'bootstrap file untrusted')
        raw=os.read(fd,MAX+1);after=os.fstat(fd)
        require(len(raw)==s.st_size and (s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)==(after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns),'bootstrap file changed')
        return raw
    finally:os.close(fd)

def pairs(rows):
    result={}
    for k,v in rows:
        require(k not in result,'duplicate config key');result[k]=v
    return result

def cleanup_pending(config,owner,check=True):
    fd=directory(config.parent,owner,check)
    try:
        try:s=os.stat('.control-bootstrap.pending',dir_fd=fd,follow_symlinks=False)
        except FileNotFoundError:return
        require(stat.S_ISREG(s.st_mode)and s.st_uid==owner and not s.st_mode&0o022 and s.st_nlink in (1,2),'bootstrap pending file untrusted')
        os.unlink('.control-bootstrap.pending',dir_fd=fd);os.fsync(fd)
    finally:os.close(fd)

def write_all(fd,raw):
    view=memoryview(raw)
    while view:
        n=os.write(fd,view);require(n>0,'bootstrap short write');view=view[n:]

def publish_once(config,raw,owner,check=True):
    """Atomic, never replace another writer's config. Recover the known pending link next run."""
    fd=directory(config.parent,owner,check);name='.control-bootstrap.pending'
    try:
        f=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o644,dir_fd=fd)
        try:write_all(f,raw);os.fchmod(f,0o644);os.fsync(f)
        finally:os.close(f)
        try:os.link(name,config.name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False);os.fsync(fd)
        finally:os.unlink(name,dir_fd=fd);os.fsync(fd)
    finally:os.close(fd)

def write_info(config,info,owner,check):
    raw=(json.dumps(info,sort_keys=True)+'\n').encode()
    target=config.parent/'control-info.json'
    if os.path.lexists(target)and ordinary(target,{owner})==raw:return
    fd=directory(config.parent,owner,check);tmp='.control-info.pending'
    try:
        for name in (tmp,'control-info.json'):
            try:s=os.stat(name,dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:continue
            require(stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022,'bootstrap info path untrusted')
            if name==tmp:os.unlink(tmp,dir_fd=fd)
        f=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o644,dir_fd=fd)
        try:write_all(f,raw);os.fchmod(f,0o644);os.fsync(f)
        finally:os.close(f)
        os.replace(tmp,'control-info.json',src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd)
    finally:os.close(fd)

def select_address(routes,addresses):
    require(isinstance(routes,list)and isinstance(addresses,list),'network status invalid')
    candidates=[]
    for r in routes:
        if not isinstance(r,dict)or r.get('dst')!='default':continue
        dev=r.get('dev');metric=r.get('metric',0)
        if isinstance(dev,str)and re.fullmatch(r'[A-Za-z0-9_.:-]{1,32}',dev)and type(metric)is int and metric>=0:candidates.append((metric,dev))
    require(candidates,'private LAN default route unavailable')
    best=min(n for n,_ in candidates);devices={d for n,d in candidates if n==best}
    require(len(devices)==1,'ambiguous primary LAN route');dev=next(iter(devices));found=[]
    for row in addresses:
        if not isinstance(row,dict)or row.get('ifname')!=dev:continue
        for a in row.get('addr_info',[]):
            if not isinstance(a,dict)or a.get('family')!='inet'or a.get('scope')!='global'or any(a.get(f)for f in ('tentative','deprecated')):continue
            try:
                ip=ipaddress.ip_address(a['local']);prefix=a['prefixlen'];require(type(prefix)is int,'invalid LAN prefix')
                net=ipaddress.ip_network(str(ip)+'/'+str(prefix),strict=False)
                require(not ip.is_loopback and not ip.is_unspecified and not ip.is_multicast,'invalid LAN address');C.networks([str(net)])
                found.append((str(ip),str(net)))
            except (ValueError,KeyError,TypeError):continue
    require(len(set(found))==1,'one private primary IPv4 address required');return found[0]

def tls_tool():
    spec=importlib.util.spec_from_file_location('control_tls',Path(__file__).with_name('provision-tls.py'))
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def make_tls(output,hostname,ip):
    return tls_tool().provision(output,hostname,ip)

def verify_tls(cfg,service_uid):
    fds=[]
    try:
        cert=ordinary(Path(cfg['cert']),{0,service_uid});ordinary(Path(cfg['key']),{service_uid},True)
        for name,private in (('cert',False),('key',True)):
            fd=os.open(cfg[name],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC);fds.append(fd)
            st=os.fstat(fd)
            require(stat.S_ISREG(st.st_mode)and st.st_nlink==1 and st.st_uid in ({service_uid}if private else {0,service_uid})and not st.st_mode&(0o077 if private else 0o022)and 0<st.st_size<=MAX,'TLS file untrusted')
        # Freeze the fingerprint and pair check to the same held cert/key, even if the service UID replaces a name.
        cert=os.read(fds[0],MAX+1);os.lseek(fds[0],0,os.SEEK_SET)
        fingerprint=hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.decode('ascii'))).hexdigest()
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain('/proc/self/fd/'+str(fds[0]),'/proc/self/fd/'+str(fds[1]))
        host=urlsplit(cfg['origin']).hostname
        try:ipaddress.ip_address(host);flag='-checkip'
        except ValueError:flag='-checkhost'
        command=['/usr/bin/openssl','x509','-in','/proc/self/fd/'+str(fds[0]),'-noout',flag,host]
        checked=subprocess.run(command,pass_fds=(fds[0],),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                               text=True,check=True,timeout=10,env={'PATH':'/usr/bin:/bin','LANG':'C','LC_ALL':'C'})
        # Some OpenSSL versions report a SAN mismatch on stdout with exit zero.
        # Require the exact positive result as well; unknown output fails closed.
        expected=('IP' if flag=='-checkip' else 'Hostname')+' '+host+' does match certificate'
        if checked.returncode!=0 or checked.stdout.strip()!=expected:
            raise subprocess.CalledProcessError(checked.returncode or 1,command)
        return fingerprint
    finally:
        for fd in fds:os.close(fd)

def recover_tls_pending(state,owner,service_uid,name='tls.pending'):
    require(name in ('tls.pending','tls'),'invalid unpublished TLS directory')
    path=state/name
    if not os.path.lexists(path):return
    st=path.lstat();require(stat.S_ISDIR(st.st_mode)and st.st_uid in (owner,service_uid)and st.st_mode&0o777==0o700,'pending TLS directory untrusted')
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        # CAP_DAC_READ_SEARCH permits opening this service-owned 0700 directory,
        # but not unlinking inside it. Reclaim ownership with CAP_CHOWN first.
        os.fchown(fd,owner,-1)
        names=os.listdir(fd);require(set(names)<={'cert.pem','key.pem'},'unexpected pending TLS file')
        for name in names:
            row=os.stat(name,dir_fd=fd,follow_symlinks=False)
            require(stat.S_ISREG(row.st_mode)and row.st_uid in (owner,service_uid)and row.st_nlink==1,'pending TLS file untrusted')
        for name in names:os.unlink(name,dir_fd=fd)
        os.fsync(fd)
    finally:os.close(fd)
    path.rmdir()
    parent=os.open(state,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(parent)
    finally:os.close(parent)

def bootstrap(config,state,*,hostname,address,ready,synchronized,owner=0,service_uid,service_gid,check_ancestors=True,make_tls=make_tls,verify_tls=verify_tls):
    config,state=Path(config),Path(state)
    fd=directory(state,owner,check_ancestors);lock=None
    try:
        lock=os.open('lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
        ls=os.fstat(lock);require(stat.S_ISREG(ls.st_mode)and ls.st_uid==owner and ls.st_nlink==1 and not ls.st_mode&0o077,'bootstrap lock untrusted');fcntl.flock(lock,fcntl.LOCK_EX)
        cleanup_pending(config,owner,check_ancestors)
        if os.path.lexists(config):cfg=json.loads(ordinary(config,{owner}),object_pairs_hook=pairs)
        else:
            require(not os.path.lexists(config.parent/'control-info.json'),'published owner configuration is missing; restore it without rotating the certificate')
            require(ready,'waiting for critical firstboot');require(synchronized,'waiting for synchronized clock');require(address is not None,'waiting for private LAN')
            ip,net=address;C.networks([net]);require(ipaddress.ip_address(ip)in ipaddress.ip_network(net),'LAN address differs')
            # The endpoint is pinned by IP. An unsuitable firstboot hostname must
            # not prevent provisioning; omit it in favour of a fixed safe DNS SAN.
            hostname=tls_tool().hostname_for_tls(hostname)
            tls=state/'tls'
            cfg={'bind':ip,'port':8443,'origin':'https://'+ip+':8443','networks':[net],'state':'/var/lib/lumenos-control','cert':str(tls/'cert.pem'),'key':str(tls/'key.pem'),'auth_socket':'/run/lumenos-control-auth.sock','kiosk_socket':'/run/lumenos-control/kiosk.sock'}
            C.validate(cfg)
            if os.path.lexists(tls):
                require(tls.is_dir()and not tls.is_symlink()and tls.stat().st_uid==service_uid and tls.stat().st_mode&0o777==0o700,'TLS directory untrusted')
                try:verify_tls(cfg,service_uid)
                except (ValueError,OSError,subprocess.SubprocessError):
                    # No config was ever published, hence this identity is unpinned.
                    recover_tls_pending(state,owner,service_uid,'tls')
            if not os.path.lexists(tls):
                recover_tls_pending(state,owner,service_uid)
                pending=state/'tls.pending';make_tls(pending,hostname,ip)
                for name,mode in (('cert.pem',0o644),('key.pem',0o600)):
                    path=pending/name;require(stat.S_ISREG(path.lstat().st_mode)and not path.is_symlink(),'TLS output refused');os.chown(path,service_uid,service_gid);path.chmod(mode)
                    f=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
                    try:os.fsync(f)
                    finally:os.close(f)
                os.chown(pending,service_uid,service_gid);pending.chmod(0o700)
                syncdir=os.open(pending,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:os.fsync(syncdir)
                finally:os.close(syncdir)
                verify_tls({**cfg,'cert':str(pending/'cert.pem'),'key':str(pending/'key.pem')},service_uid)
                os.rename(pending,tls);os.fsync(fd)
            else:require(tls.is_dir()and not tls.is_symlink()and tls.stat().st_uid==service_uid and tls.stat().st_mode&0o777==0o700,'TLS directory untrusted')
            verify_tls(cfg,service_uid)
            publish_once(config,(json.dumps(cfg,sort_keys=True,indent=2)+'\n').encode(),owner,check_ancestors)
        C.validate(cfg);fingerprint=verify_tls(cfg,service_uid)
        info={'schema':1,'base_url':cfg['origin'],'certificate_sha256':fingerprint,'address_policy':'fixed-ip-reserve-in-dhcp'}
        write_info(config,info,owner,check_ancestors);return info
    finally:
        if lock is not None:os.close(lock)
        os.close(fd)

def network_json(args):
    p=subprocess.run(['/usr/sbin/ip','-j','-4',*args],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=5,check=True)
    require(len(p.stdout)<=MAX,'network status too large');return json.loads(p.stdout)

def systemctl(*args):
    subprocess.run(['/usr/bin/systemctl',*args],check=True,timeout=5,env={'PATH':'/usr/bin:/bin','LANG':'C'})

def write_status(path,value,owner,check):
    """Bounded public runtime status: no credentials, certificate bytes or exception text."""
    raw=(json.dumps(value,sort_keys=True)+'\n').encode();require(len(raw)<=4096,'bootstrap status too large')
    parent=directory(path.parent,owner,check);name='.'+path.name+'.pending'
    try:
        for leaf in (name,path.name):
            try:st=os.stat(leaf,dir_fd=parent,follow_symlinks=False)
            except FileNotFoundError:continue
            require(stat.S_ISREG(st.st_mode)and st.st_uid==owner and st.st_nlink==1 and not st.st_mode&0o022,'runtime status untrusted')
            if leaf==name:os.unlink(leaf,dir_fd=parent)
        fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o644,dir_fd=parent)
        try:write_all(fd,raw);os.fchmod(fd,0o644)
        finally:os.close(fd)
        os.replace(name,path.name,src_dir_fd=parent,dst_dir_fd=parent)
    finally:os.close(parent)

def run_once(*,config,state,status,done,hostname,ready,synchronized,service_uid,service_gid,owner=0,check_ancestors=True,address_reader,assigned_reader=None,before_provision=lambda:None,
             start=lambda:systemctl('--no-block','start','lumenos-control.service'),
             stop_retry=lambda:systemctl('--no-block','stop','lumenos-control-bootstrap.timer')):
    # This is a per-boot latch, never a durable declaration that the IP stays valid.
    if os.path.lexists(done):
        ordinary(done,{owner});return 0
    cleanup_pending(config,owner,check_ancestors)
    result={'schema':1,'updated_at':int(time.time())}
    if os.path.lexists(config):
        # Existing operator configuration has its own independent boot trigger.
        # Discovery SAN checks must not become a new prerequisite for that service.
        cfg=json.loads(ordinary(config,{owner}),object_pairs_hook=pairs);C.validate(cfg)
        result.update(state='configured',base_url=cfg['origin'])
        if assigned_reader is not None:
            try:result['bind_present']=cfg['bind']in assigned_reader()
            except (ValueError,OSError,subprocess.SubprocessError):result['bind_present']=None
            if result['bind_present']is False:
                result['reason']='The configured address is no longer assigned. Restore its DHCP reservation or ask the administrator to migrate the address and certificate pin.'
        try:
            fingerprint=verify_tls(cfg,service_uid)
            write_info(config,{'schema':1,'base_url':cfg['origin'],'certificate_sha256':fingerprint,'address_policy':'fixed-ip-reserve-in-dhcp'},owner,check_ancestors)
        except (ValueError,OSError,S.ServiceError,subprocess.SubprocessError):
            result['discovery_warning']='Certificate discovery could not be verified. Existing owner configuration was preserved.'
    else:
        reason=None
        if os.path.lexists(config.parent/'control-info.json'):reason='Owner settings configuration is missing. Ask the administrator to restore it; the certificate identity was preserved.'
        elif not ready:reason='Finish first-boot setup to enable the settings website.'
        elif not synchronized:reason='Connect the Mirror to the internet so its clock can synchronize.'
        else:
            try:address=address_reader()
            except (ValueError,OSError,subprocess.SubprocessError):address=None
            if address is None:reason='Connect to one private IPv4 LAN. Check Wi-Fi and the DHCP reservation.'
        if reason:
            write_status(status,{**result,'state':'waiting','reason':reason},owner,check_ancestors);return 0
        before_provision()
        info=bootstrap(config,state,hostname=hostname,address=address,ready=True,synchronized=True,owner=owner,service_uid=service_uid,service_gid=service_gid,
                       check_ancestors=check_ancestors,make_tls=make_tls,verify_tls=verify_tls)
        result.update(state='ready',base_url=info['base_url'])
    write_status(status,result,owner,check_ancestors)
    # Existing configuration belongs to its independent boot timer, including
    # an operator Stop/Disable issued before this discovery attempt runs.
    if result['state']=='ready':start()
    write_status(done,{'schema':1,'state':'complete'},owner,check_ancestors)
    stop_retry()
    return 0

def attempt_once(**options):
    """Normal waits cost no attempts. Failed or interrupted provisioning is capped
    per boot; status is current even when OpenSSL fails. No exception text is public."""
    status,done=options['status'],options['done']
    owner=options.get('owner',0);check=options.get('check_ancestors',True)
    if os.path.lexists(done):return run_once(**options)
    counter=status.parent/'attempts.json';used=0
    if os.path.lexists(counter):
        record=json.loads(ordinary(counter,{owner}),object_pairs_hook=pairs)
        require(set(record)=={'schema','attempts'}and record['schema']==1 and type(record['attempts'])is int and 0<=record['attempts']<=MAX_ATTEMPTS,'bootstrap attempt counter untrusted')
        used=record['attempts']
    debited=False
    def debit():
        nonlocal used,debited
        if not debited:
            used+=1;write_status(counter,{'schema':1,'attempts':used},owner,check);debited=True
    def failed(category):
        retrying=used<MAX_ATTEMPTS
        write_status(status,{'schema':1,'state':'failed','category':category,'updated_at':int(time.time()),'attempts':used,
            'retrying':retrying,'retry_after_s':60 if retrying else None,
            'reason':'Settings website setup failed. It will retry shortly.'if retrying else 'Settings website setup stopped after repeated failures. Ask the administrator to inspect the bootstrap status before retrying.'},owner,check)
        if not retrying:
            write_status(done,{'schema':1,'state':'failed'},owner,check)
            options.get('stop_retry',lambda:systemctl('--no-block','stop','lumenos-control-bootstrap.timer'))()
        return 0
    if used>=MAX_ATTEMPTS:return failed('attempt_limit')
    try:
        return run_once(**options,before_provision=debit)
    except (ValueError,OSError,S.ServiceError,subprocess.SubprocessError)as error:
        debit()
        print('Owner site bootstrap attempt failed: '+type(error).__name__,file=sys.stderr)
        return failed(type(error).__name__)

def main():
    require(os.geteuid()==0,'bootstrap must run as root')
    account=pwd.getpwnam('lumenos-control');runtime=Path('/run/lumenos-control-bootstrap')
    return attempt_once(config=Path('/etc/lumenos/control.json'),state=Path('/var/lib/lumenos-control-bootstrap'),status=runtime/'status.json',done=runtime/'done',
        hostname=Path('/etc/hostname').read_text().strip(),ready=Path('/var/lib/mirror-firstboot/critical.done').is_file(),
        synchronized=Path('/run/systemd/timesync/synchronized').is_file(),service_uid=account.pw_uid,service_gid=account.pw_gid,
        address_reader=lambda:select_address(network_json(['route','show','default']),network_json(['address','show','up'])),
        assigned_reader=lambda:{entry['local']for row in network_json(['address','show','up'])for entry in row.get('addr_info',[])if entry.get('family')=='inet'and isinstance(entry.get('local'),str)})

if __name__=='__main__':
    try:raise SystemExit(main())
    except (ValueError,OSError,S.ServiceError,subprocess.SubprocessError)as error:
        print('Owner site bootstrap failed: '+type(error).__name__,file=sys.stderr);raise SystemExit(1)
