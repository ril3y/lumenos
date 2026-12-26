"""Root-side registered service policy. No network input can name a unit or pathname.
The backend is injected in tests; production executes fixed systemctl argv without a shell.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time

ID=re.compile(r'[a-z][a-z0-9-]{0,31}\Z')
UNIT=re.compile(r'lumenos-[a-z0-9][a-z0-9-]{0,63}\.service\Z')
DENIED={'lumenos-control','lumenos-web','lumenos-kiosk','lumenos-compositor','lumenos-update','lumenos-os-update','lumenos-boot-ok','lumenos-gc520-session','lumenos-media'}
MARKERS={'presence-marker':'enable-presence-cam-prototype','dim-marker':'enable-dim-prototype','light-marker':'enable-als-windows-prototype','wakeword-marker':'enable-wakeword'}
BUILTINS={'presence-cam':('lumenos-presence-cam.service','presence-marker',['camera']),
          'wakeword':('lumenos-wakeword.service','wakeword-marker',['microphone','network']),'dim':('lumenos-dim.service','dim-marker',[]),'lightsensor':('lumenos-lightsensor.service','light-marker',['camera'])}
PRECONDITIONS={'wakeword':Path('/etc/lumenos/wakeword.json')}
MODES=('automatic','manual','off')
class ServiceError(Exception):pass

def require(test,code):
    if not test:raise ServiceError(code)
def pairs(rows):
    d={}
    for k,v in rows:
        require(k not in d,'service_json_invalid');d[k]=v
    return d

def parse(raw,limit=4096):
    require(isinstance(raw,bytes)and 0<len(raw)<=limit,'service_json_invalid')
    try:return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _:(_ for _ in ()).throw(ServiceError('service_json_invalid')))
    except (ValueError,RecursionError):raise ServiceError('service_json_invalid')from None

def validate_entry(row,id):
    require(isinstance(row,dict)and set(row)=={'schema','id','name','unit','description','uses','modes','default','requires','conflicts','logs'},'service_registry_invalid')
    require(type(row['schema'])is int and row['schema']==1 and isinstance(id,str)and ID.fullmatch(id)and row['id']==id,'service_registry_invalid')
    require(isinstance(row['unit'],str)and UNIT.fullmatch(row['unit'])and row['unit'][:-8]not in DENIED and not row['unit'].startswith(('lumenos-control-','lumenos-update-','lumenos-web-','lumenos-kiosk-','lumenos-compositor-')),'service_unit_refused')
    for key,limit in (('name',80),('description',512)):
        require(isinstance(row[key],str)and 0<len(row[key])<=limit and all(ord(c)>=32 and ord(c)!=127 for c in row[key]),'service_registry_invalid')
    require(row['modes']==list(MODES)and row['default']=='off'and row['logs']is False,'service_registry_invalid')
    for key,allowed in (('uses',{'camera','microphone','network','location'}),('requires',set(MARKERS))):
        require(isinstance(row[key],list)and len(row[key])<=4 and all(isinstance(v,str)and v in allowed for v in row[key])and len(row[key])==len(set(row[key])),'service_registry_invalid')
    require(isinstance(row['conflicts'],list)and len(row['conflicts'])<=8 and all(isinstance(v,str)and ID.fullmatch(v)and v!=id for v in row['conflicts'])and len(set(row['conflicts']))==len(row['conflicts']),'service_registry_invalid')
    if id in BUILTINS:
        unit,marker,uses=BUILTINS[id];require(row['unit']==unit and row['requires']==[marker]and row['uses']==uses,'service_registry_invalid')
    else:
        # A future root package installer may write this record; the HTTP API never registers one.
        require(id.startswith('app-')and row['unit']=='lumenos-'+id+'.service'and row['requires']==[],'service_registry_invalid')
    return row

def policy_pin(row):return hashlib.sha256(json.dumps(row,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def directory(path,owner=0,create=False):
    """Walk from / using held fds. Root-owned, non-writable ancestors; never follow symlinks."""
    path=Path(path);require(path.is_absolute(),'service_path_invalid')
    fd=os.open('/',os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        root=os.fstat(fd);require(root.st_uid==0 and not root.st_mode&0o022,'service_directory_untrusted')
        for i,part in enumerate(path.parts[1:]):
            require(part not in ('.','..'),'service_path_invalid')
            if create and i==len(path.parts)-2:
                try:os.mkdir(part,0o700,dir_fd=fd);os.fsync(fd)
                except FileExistsError:pass
            nxt=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
            s=os.fstat(nxt)
            # Test owner permits isolated test directories; production accepts root only.
            if s.st_uid!=owner or s.st_mode&0o022:
                os.close(nxt);raise ServiceError('service_directory_untrusted')
            os.close(fd);fd=nxt
        return fd
    except BaseException:os.close(fd);raise

def read_at(fd,name,owner,limit=4096,*,empty=False,mode=None):
    file=os.open(name,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
    try:
        s=os.fstat(file);require(stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022 and (mode is None or stat.S_IMODE(s.st_mode)==mode)and (0<=s.st_size<=limit if empty else 0<s.st_size<=limit),'service_file_untrusted')
        raw=os.read(file,limit+1);after=os.fstat(file)
        require(len(raw)==s.st_size and (s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)==(after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns),'service_file_changed');return raw
    finally:os.close(file)

def load_registry(path='/usr/share/lumenos/services',*,owner=0,check_ancestors=True):
    path=Path(path);fd=directory(path,owner)if check_ancestors else os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        names=os.listdir(fd);require(len(names)<=32 and all(n.endswith('.json')for n in names),'service_registry_invalid')
        rows={}
        for name in sorted(names):
            id=name[:-5];rows[id]=validate_entry(parse(read_at(fd,name,owner)),id)
        require(all(c in rows and id in rows[c]['conflicts']for id,row in rows.items()for c in row['conflicts']),'service_registry_conflict_invalid')
        require(len({r['unit']for r in rows.values()})==len(rows),'service_registry_invalid');return rows
    except OSError:raise ServiceError('service_registry_unavailable')from None
    finally:os.close(fd)

def wakeword_check(live):
    """Only negative evidence from the fixed --check command; never a portable pass claim."""
    expected='/usr/bin/python3 -I /opt/lumenos/wakeword/lumenos-wakeword --check'
    for block in re.findall(r'\{([^{}]*)\}',live.get('ExecStartPre','')):
        args=re.search(r'(?:^|;)\s*argv\[\]=([^;]*);',block)
        if not args or args[1].strip()!=expected:continue
        result=re.search(r'(?:^|;)\s*code=(exited|killed|dumped)\s*;\s*status=([0-9]+)(?:/[A-Z][A-Z0-9_]*)?\s*(?:;|$)',block)
        if not result:continue
        code,status=result[1],int(result[2])
        if code=='exited'and status==0:continue
        return {'state':'failed','reason':'illegal-instruction'if code in ('killed','dumped')and status==4 else 'configuration-invalid'if code=='exited'and status==2 else 'runtime-check-failed'}
    return None

class Systemd:
    def call(self,args):
        try:
            result=subprocess.run(['/usr/bin/systemctl','--no-pager','--no-ask-password',*args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={'PATH':'/usr/bin','LANG':'C','SYSTEMD_COLORS':'0'},timeout=5,check=False)
            limit=131072 if len(args)>1 and args[0]=='show'and args[1].startswith('--property=Id,')else 16384
            require(result.returncode==0 and len(result.stdout)<=limit,'service_command_failed');return result.stdout.decode('utf-8','strict')
        except (OSError,ValueError,subprocess.TimeoutExpired):raise ServiceError('service_command_failed')from None
    def status(self,unit):
        text=self.call(['show','--property=LoadState,ActiveState,SubState,UnitFileState,ActiveEnterTimestamp,ExecMainStatus,NRestarts,Names,Result,ExecStartPre','--',unit]);row={}
        for line in text.splitlines():
            if '='in line:
                k,v=line.split('=',1);require(k not in row and len(v)<=4096,'service_status_invalid');row[k]=v[:4096]if k=='ExecStartPre'else v[:256]
        aliases=row.get('Names',unit).split()
        require(unit in aliases and all(not n.endswith('.service')or n[:-8]not in DENIED for n in aliases),'service_unit_refused')
        return row
    def status_many(self,units):
        units=list(dict.fromkeys(units));require(0<len(units)<=128,'service_status_invalid')
        text=self.call(['show','--property=Id,LoadState,ActiveState,SubState,UnitFileState,ActiveEnterTimestamp,ExecMainStatus,NRestarts,Names,Result,ExecStartPre','--',*units]);result={}
        for block in text.strip().split('\n\n'):
            row={}
            for line in block.splitlines():
                if '='not in line:continue
                key,value=line.split('=',1);require(key not in row and len(value)<=4096,'service_status_invalid');row[key]=value
            unit=row.get('Id');require(unit in units and unit not in result,'service_unit_refused')
            aliases=row.get('Names','').split()
            require((unit in aliases or row.get('LoadState')=='not-found'and not aliases)and all(not n.endswith('.service')or n[:-8]not in DENIED for n in aliases),'service_unit_refused')
            result[unit]={k:v[:4096]if k=='ExecStartPre'else v[:256]for k,v in row.items()}
        require(set(result)==set(units),'service_status_invalid');return result
    def command(self,op,unit):
        require(op in ('start','stop','restart','enable','disable'),'service_action_invalid');self.call([op,'--',unit])

def write_all(fd,raw):
    view=memoryview(raw)
    while view:
        count=os.write(fd,view);require(count>0,'service_write_failed');view=view[count:]

class PrivacyPolicy:
    """One atomic root-owned allow gate per sensor, shared with native unit Conditions.
    Missing/untrusted gates deny. No JSON/sentinel split-brain on power loss.
    """
    def __init__(self,path=Path('/etc/lumenos/privacy'),owner=0):self.path=Path(path);self.owner=owner
    def allowed(self,sensor):
        require(sensor in ('camera','microphone'),'privacy_sensor_invalid')
        try:
            fd=directory(self.path,self.owner)
            try:return read_at(fd,sensor+'-allowed',self.owner,128)==b'allowed\n'
            finally:os.close(fd)
        except (OSError,ServiceError):return False
    def blocked(self,uses):return [sensor for sensor in ('camera','microphone')if sensor in uses and not self.allowed(sensor)]
    def set(self,sensor,allowed):
        require(sensor in ('camera','microphone')and type(allowed)is bool,'privacy_fields_invalid')
        fd=directory(self.path,self.owner,create=True);name=sensor+'-allowed'
        try:
            if allowed:
                tmp='allow-'+os.urandom(8).hex()+'.tmp';file=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o644,dir_fd=fd)
                try:write_all(file,b'allowed\n');os.fchmod(file,0o644);os.fsync(file);os.rename(tmp,name,src_dir_fd=fd,dst_dir_fd=fd)
                finally:
                    os.close(file)
                    try:os.unlink(tmp,dir_fd=fd)
                    except FileNotFoundError:pass
            else:
                try:os.unlink(name,dir_fd=fd)
                except FileNotFoundError:pass
            os.fsync(fd)
        finally:os.close(fd)

class Manager:
    def __init__(self,registry,*,backend=None,markers=Path('/etc/lumenos/sensors'),state=Path('/var/lib/lumenos-service-control'),owner=0,privacy=None,settings=Path('/etc/lumenos/settings.json')):
        self.registry=registry;self.backend=backend or Systemd();self.markers=Path(markers);self.state=Path(state);self.owner=owner;self.privacy=privacy or PrivacyPolicy(owner=owner)
        self.settings=Path(settings)
    def _directories(self):
        # The packaged state dir exists via StateDirectory; sensors may be absent on a fresh image.
        for path in (self.markers,self.state):
            fd=directory(path,self.owner,create=True);os.close(fd)
    def gate_names(self,row):
        return [MARKERS[m]for m in row['requires']]or ['enable-'+row['id']]
    def gate(self,row):
        try:fd=directory(self.markers,self.owner)
        except FileNotFoundError:return False
        try:
            for name in self.gate_names(row):
                try:read_at(fd,name,self.owner,128,empty=True)
                except FileNotFoundError:return False
            return True
        except OSError:raise ServiceError('service_gate_invalid')from None
        finally:os.close(fd)
    def set_gate(self,row,present):
        fd=directory(self.markers,self.owner,create=True)
        try:
            for name in self.gate_names(row):
                try:
                    old=read_at(fd,name,self.owner,128,empty=True)
                except FileNotFoundError:old=None
                if present and old is None:
                    f=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o644,dir_fd=fd)
                    try:write_all(f,b'enabled\n');os.fchmod(f,0o644);os.fsync(f)
                    finally:os.close(f)
                if not present and old is not None:os.unlink(name,dir_fd=fd)
            os.fsync(fd)
        except OSError:raise ServiceError('service_gate_invalid')from None
        finally:os.close(fd)
    def configured(self,id):
        path=PRECONDITIONS.get(id)
        if path is None:return True
        try:
            fd=directory(path.parent,self.owner)
            try:read_at(fd,path.name,self.owner,16384)
            finally:os.close(fd)
            return True
        except (OSError,ServiceError):return False
    def status(self,id,live=None):
        row=self.registry[id];live=self.backend.status(row['unit'])if live is None else live;gate=self.gate(row);enabled=live.get('UnitFileState','unknown')
        active=live.get('ActiveState','unknown');mode='automatic'if enabled=='enabled'and gate else 'manual'if gate else 'off'
        return {k:row[k]for k in ('id','name','description','uses','conflicts')}|{'mode':mode,'active':active,'sub':live.get('SubState','unknown'),'enabled':enabled,'since':live.get('ActiveEnterTimestamp',''),
            'exit_code':live.get('ExecMainStatus',''),'restarts':live.get('NRestarts',''),'requires_ok':gate,'available':live.get('LoadState')=='loaded',
            'result':live.get('Result','unknown'),'runtime_check':wakeword_check(live)if id=='wakeword'else None,
            'privacy_blocked':self.privacy.blocked(row['uses']),'configured':self.configured(id),'inconsistent':(active not in ('inactive','failed')and not gate)or(enabled=='enabled'and not gate)}
    def snapshot(self):
        try:raw=self.backend.status_many([r['unit']for r in self.registry.values()])if hasattr(self.backend,'status_many')else {}
        except ServiceError:raw={}
        result=[]
        for id,row in self.registry.items():
            try:result.append(self.status(id,raw.get(row['unit'])))
            except (ServiceError,OSError):result.append({k:row[k]for k in ('id','name','description','uses','conflicts')}|{'available':False,'mode':'unknown','active':'unknown','requires_ok':False,'error':'service_unavailable'})
        return result
    def _settings(self):
        fd=directory(self.settings.parent,self.owner)
        try:
            try:value=parse(read_at(fd,self.settings.name,self.owner,16384,mode=0o644),16384)
            except FileNotFoundError:value={}
            require(isinstance(value,dict),'service_settings_invalid');return value
        finally:os.close(fd)
    def display_status(self):
        error=None;token=None
        try:
            settings=self._settings();value=settings.get('idleSleepSec')
            token=hashlib.sha256(json.dumps(settings,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
            require(value is None or type(value)is int and 1<=value<=86400,'service_settings_invalid')
        except (OSError,ServiceError,ValueError):value=None;error='service_settings_invalid'
        raw={}
        if hasattr(self.backend,'status_many'):
            try:raw=self.backend.status_many([self.registry[id]['unit']for id in ('dim','presence-cam')])
            except ServiceError:pass
        def status(id):
            try:return self.status(id,raw.get(self.registry[id]['unit']))
            except (ServiceError,OSError):return {'id':id,'mode':'unknown','active':'unknown','available':False,'error':'service_unavailable'}
        return {'idleSleepSec':value,'error':error,'token':token,'service':status('dim'),'presence_service':status('presence-cam')}
    def set_idle(self,seconds,expected):
        require(type(seconds)is int and 10<=seconds<=3600,'service_settings_invalid')
        require(isinstance(expected,str)and re.fullmatch('[0-9a-f]{64}',expected),'service_settings_invalid')
        self._directories();state=directory(self.state,self.owner)
        lock=os.open('lock',os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=state)
        try:
            info=os.fstat(lock);require(stat.S_ISREG(info.st_mode)and info.st_uid==self.owner and info.st_nlink==1 and stat.S_IMODE(info.st_mode)==0o600,'service_lock_untrusted')
            fcntl.flock(lock,fcntl.LOCK_EX)
            value=self._settings();token=hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest();require(token==expected,'service_settings_changed')
            if type(value.get('idleSleepSec'))is int and value['idleSleepSec']==seconds:return self.display_status()
            self.rate(state);self.audit(state,'display.intent','dim','set-idle',str(seconds))
            value['idleSleepSec']=seconds;raw=(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode();require(len(raw)<=16384,'service_settings_invalid')
            fd=directory(self.settings.parent,self.owner);tmp='.idle-'+os.urandom(8).hex()+'.tmp'
            try:
                file=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
                try:write_all(file,raw);os.fchmod(file,0o644);os.fsync(file)
                finally:os.close(file)
                os.rename(tmp,self.settings.name,src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd)
            finally:
                try:os.unlink(tmp,dir_fd=fd)
                except FileNotFoundError:pass
                finally:os.close(fd)
            self.audit(state,'display.result','dim','set-idle',str(seconds));return self.display_status()
        finally:os.close(lock);os.close(state)
    def audit(self,fd,event,id,op,mode=None,error=None):
        raw=(json.dumps({'ts':int(time.time()),'event':event,'id':id,'op':op,'mode':mode,'error':error},sort_keys=True)+'\n').encode()
        f=os.open('audit.jsonl',os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
        try:
            s=os.fstat(f);require(stat.S_ISREG(s.st_mode)and s.st_uid==self.owner and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600,'service_audit_untrusted')
            write_all(f,raw);os.fsync(f);os.fsync(fd)
        finally:os.close(f)
    def rate(self,fd):
        # Shared, boot-relative helper limit. A reboot resets it; wall clock/NTP cannot extend it.
        now=time.monotonic();boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        try:data=parse(read_at(fd,'rate.json',self.owner))
        except FileNotFoundError:data={'boot':boot,'start':now,'count':0}
        require(set(data)=={'boot','start','count'}and type(data['start'])in (int,float)and type(data['count'])is int,'service_rate_state_invalid')
        if data['boot']!=boot or not 0<=now-data['start']<60:data={'boot':boot,'start':now,'count':0}
        require(data['count']<12,'service_rate_limited');data['count']+=1
        tmp='rate-'+os.urandom(8).hex()+'.tmp'
        f=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
        try:
            s=os.fstat(f);require(stat.S_ISREG(s.st_mode)and s.st_uid==self.owner and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600,'service_rate_state_invalid')
            write_all(f,json.dumps(data).encode());os.fsync(f)
            os.rename(tmp,'rate.json',src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd)
        finally:
            os.close(f)
            try:os.unlink(tmp,dir_fd=fd)
            except FileNotFoundError:pass
    def dispatch(self,value):
        if isinstance(value,dict)and value=={'op':'snapshot'}:return self.snapshot()
        if isinstance(value,dict)and value=={'op':'display-settings'}:return self.display_status()
        if isinstance(value,dict)and set(value)=={'op','seconds','expected'}and value['op']=='set-idle':return self.set_idle(value['seconds'],value['expected'])
        require(isinstance(value,dict)and set(value)in ({'op','id'},{'op','id','policy'},{'op','id','mode','policy'}),'service_fields_invalid')
        op=value['op'];id=value['id'];mode=value.get('mode')
        require(isinstance(id,str)and id in self.registry,'service_unknown')
        require(op in ('status','start','stop','restart','mode')and (set(value)=={'op','id','mode','policy'}if op=='mode'else set(value)=={'op','id'}if op=='status'else set(value)=={'op','id','policy'})and (mode in MODES if op=='mode'else mode is None),'service_action_invalid')
        if op=='status':return self.status(id)
        require(value['policy']==policy_pin(self.registry[id]),'service_registry_changed')
        self._directories();fd=directory(self.state,self.owner)
        lock=os.open('lock',os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
        try:
            s=os.fstat(lock);require(stat.S_ISREG(s.st_mode)and s.st_uid==self.owner and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600,'service_lock_untrusted')
            fcntl.flock(lock,fcntl.LOCK_EX);self.rate(fd);self.audit(fd,'service.intent',id,op,mode)
            attempted=False
            try:
                row=self.registry[id];before=self.status(id);require(before['available'],'service_unavailable')
                turning_on=op in ('start','restart')or op=='mode'and mode=='automatic'
                if turning_on or op=='mode'and mode=='manual':
                    require(not before['privacy_blocked'],'service_privacy_blocked');require(before['configured'],'service_not_configured')
                if turning_on:
                    require(id!='wakeword'or not before.get('runtime_check')or before['runtime_check'].get('reason')=='configuration-invalid','service_runtime_check_failed')
                    for other in row['conflicts']:
                        conflict=self.status(other);require(conflict['mode']=='off'and conflict['active']in ('inactive','failed')and conflict['enabled']not in ('enabled','enabled-runtime'),'service_conflict')
                if op in ('start','restart'):require(before['requires_ok'],'service_is_off')
                if id=='wakeword'and turning_on:attempted=True
                if op=='mode':
                    self.backend.command('enable'if mode=='automatic'else 'disable',row['unit'])
                    if mode=='off':
                        self.backend.command('stop',row['unit']);require(self.status(id)['active']in ('inactive','failed'),'service_stop_unconfirmed');self.set_gate(row,False)
                    else:
                        self.set_gate(row,True)
                        if mode=='automatic':self.backend.command('start',row['unit'])
                else:self.backend.command(op,row['unit'])
                result=self.status(id)
                require(result['available']and (result['active']=='active'if turning_on else True),'service_start_unconfirmed')
                if op=='stop':require(result['active']in ('inactive','failed'),'service_stop_unconfirmed')
                if op=='mode':require(result['mode']==mode and (result['enabled']=='enabled'if mode=='automatic'else result['enabled']=='disabled'),'service_mode_unconfirmed')
                self.audit(fd,'service.result',id,op,mode);return result
            except (ServiceError,OSError)as exc:
                code=str(exc)if isinstance(exc,ServiceError)else 'service_io_failed'
                if attempted:
                    # Same root lock, no second rate budget. Deny restart first; keep config/token.
                    clean=True
                    try:self.set_gate(row,False)
                    except (ServiceError,OSError):clean=False
                    for action in ('disable','stop'):
                        try:self.backend.command(action,row['unit'])
                        except (ServiceError,OSError):clean=False
                    try:
                        after=self.status(id)
                        clean=clean and after['available']and not after['requires_ok']and after['enabled']=='disabled'and after['active']in ('inactive','failed')
                    except (ServiceError,OSError):clean=False
                    code='service_enable_failed_off'if clean else 'service_enable_cleanup_unconfirmed'
                if attempted:
                    try:self.audit(fd,'service.result',id,op,mode,code)
                    except (ServiceError,OSError):pass
                else:self.audit(fd,'service.result',id,op,mode,code)
                raise ServiceError(code)from None
        finally:os.close(lock);os.close(fd)
