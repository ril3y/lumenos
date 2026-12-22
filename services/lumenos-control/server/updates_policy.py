"""Fixed UI updater operations and durable background-job status. No OS apply route."""
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time
from urllib.parse import urlsplit,urlunsplit
spec=importlib.util.spec_from_file_location('update_service_safety',Path(__file__).with_name('service_policy.py'));S=importlib.util.module_from_spec(spec);spec.loader.exec_module(S)
UpdateError=S.ServiceError
UNITS={'check':'lumenos-control-ui-check.service','install':'lumenos-control-ui-install.service'}
STATE=Path('/var/lib/lumenos-control-updates')
VERSION=re.compile(r'([0-9]+)\.([0-9]+)\.([0-9]+)(?:-([0-9A-Za-z.]+))?\Z')
def version_key(v):
 S.require(isinstance(v,str)and len(v)<=96 and VERSION.fullmatch(v),'update_version_invalid');a,b,c,pre=VERSION.fullmatch(v).groups()
 return int(a),int(b),int(c),pre is None,tuple((0,int(x))if x.isdigit()else (1,x)for x in pre.split('.'))if pre is not None else ()
def boot_id():return Path('/proc/sys/kernel/random/boot_id').read_text().strip()

class Store:
 def __init__(self,path=STATE,owner=0):self.path=Path(path);self.owner=owner
 @contextlib.contextmanager
 def directory(self,create=False):
  try:fd=S.directory(self.path,self.owner,create=create)
  except FileNotFoundError:
   if create:raise
   yield None;return
  try:yield fd
  finally:os.close(fd)
 def read(self):
  with self.directory()as fd:
   if fd is None:return None
   try:value=S.parse(S.read_at(fd,'job.json',self.owner,8192),8192)
   except FileNotFoundError:return None
   S.require(isinstance(value,dict)and set(value)=={'id','op','boot','phase','requested_at','requested_mono','finished_at','outcome'}and isinstance(value['id'],str)and re.fullmatch('[0-9a-f]{32}',value['id'])and value['op']in UNITS and value['phase']in ('queued','running','done','failed')and type(value['requested_at'])in (int,float),'update_job_invalid')
   return value
 def write(self,value):
  with self.directory(True)as fd:
   name='job-'+os.urandom(8).hex()+'.tmp';file=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
   try:S.write_all(file,(json.dumps(value,sort_keys=True)+'\n').encode());os.fsync(file);os.rename(name,'job.json',src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd)
   finally:
    os.close(file)
    try:os.unlink(name,dir_fd=fd)
    except FileNotFoundError:pass
 @contextlib.contextmanager
 def lock(self):
  with self.directory(True)as fd:
   file=os.open('queue.lock',os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
   try:
    st=os.fstat(file);S.require(stat.S_ISREG(st.st_mode)and st.st_uid==self.owner and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o600,'update_lock_untrusted')
    fcntl.flock(file,fcntl.LOCK_EX);yield fd
   finally:os.close(file)

class Backend:
 def __init__(self,*,updater='/usr/local/sbin/lumenos-update',metadata=None,owner=0):
  self.updater=Path(updater);self.metadata=Path(metadata)if metadata else Path(__file__).with_name('updates-backend.json');self.owner=owner
 def cli(self,op):
  S.require(op in ('status','check','install'),'update_operation_invalid')
  manifest=self.metadata;metadata_fd=S.directory(manifest.parent,self.owner)
  try:metadata=S.parse(S.read_at(metadata_fd,manifest.name,self.owner,4096))
  finally:os.close(metadata_fd)
  fd=S.directory(self.updater.parent,self.owner)
  try:file=os.open(self.updater.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=fd)
  finally:os.close(fd)
  try:
   st=os.fstat(file);S.require(stat.S_ISREG(st.st_mode)and st.st_uid==self.owner and st.st_nlink==1 and not st.st_mode&0o022 and 0<st.st_size<=1024*1024,'update_backend_untrusted')
   raw=os.read(file,1024*1024+1);after=os.fstat(file)
   S.require(metadata.get('schema')==1 and metadata.get('bytes')==len(raw)==st.st_size and metadata.get('sha256')==hashlib.sha256(raw).hexdigest()and (st.st_size,st.st_mtime_ns,st.st_ctime_ns)==(after.st_size,after.st_mtime_ns,after.st_ctime_ns),'update_backend_mismatch')
   os.lseek(file,0,os.SEEK_SET)
  except BaseException:os.close(file);raise
  # Execute the verified held inode, not a pathname that an atomic root upgrade can replace.
  args=['/usr/bin/python3','-I','/proc/self/fd/'+str(file),'apply'if op=='install'else op,'--component','ui']
  if op=='install':args.append('--now')
  try:r=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={'PATH':'/usr/bin:/usr/local/sbin','LANG':'C'},timeout=5 if op=='status'else 840,pass_fds=(file,))
  except (OSError,subprocess.TimeoutExpired):raise UpdateError('update_command_unavailable')from None
  finally:os.close(file)
  S.require(len(r.stdout)<=65536 and r.returncode in (0,2,3),'update_command_failed')
  rows=[]
  # status is pretty JSON, apply emits bounded JSON lines.
  try:value=S.parse(r.stdout,65536)
  except UpdateError:
   for raw in r.stdout.splitlines():
    if raw:rows.append(S.parse(raw,65536))
   S.require(bool(rows),'update_reply_invalid');value=rows[-1]
  S.require(isinstance(value,dict),'update_reply_invalid');return r.returncode,value
 def status(self):return self.cli('status')[1]
 def config(self):
  path=Path('/etc/lumenos/update.conf');fd=S.directory(path.parent)
  try:raw=S.read_at(fd,path.name,0,8192).decode()
  finally:os.close(fd)
  values={}
  for line in raw.splitlines():
   if not line.strip()or line.lstrip().startswith('#'):continue
   key,sep,value=line.partition('=');S.require(bool(sep),'update_config_invalid');values[key.strip()]=value.strip().strip('"')
  uri=urlsplit(values.get('UI_CHANNEL_URL',''));S.require(uri.scheme=='https'and bool(uri.hostname)and not uri.username and not uri.password,'update_channel_invalid')
  window=values.get('INSTALL_HOURS','');S.require(window==''or re.fullmatch(r'(?:[01][0-9]|2[0-3])-(?:[01][0-9]|2[0-3])',window),'update_config_invalid')
  return {'channel':urlunsplit((uri.scheme,uri.netloc,uri.path,'','')),'install_hours':window}
 def os_status(self):
  # Fixed public metadata only; never source/evaluate os-release as shell.
  version=None
  try:
   for line in Path('/usr/lib/os-release').read_text().splitlines():
    if line.startswith('VERSION_ID='):version=line.split('=',1)[1].strip('"')[:96]
  except OSError:pass
  try:args=Path('/proc/cmdline').read_text().split()
  except OSError:args=[]
  slots=[a.split('=',1)[1]for a in args if a.startswith('lumenos.slot=')]
  return {'slot':slots[0]if len(slots)==1 and slots[0]in ('a','b')else None,'version':version,'available':None,'qualified':False}
 def activity(self):
  rows=[S.Systemd().status(unit)for unit in UNITS.values()];busy=False
  try:
   fd=S.directory('/var/lib/lumenos-update')
   try:
    lock=os.open('lock',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=fd)
    try:
     st=os.fstat(lock);S.require(stat.S_ISREG(st.st_mode)and st.st_uid==0 and st.st_nlink==1,'update_lock_untrusted')
     try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
     except BlockingIOError:busy=True
    finally:os.close(lock)
   finally:os.close(fd)
  except FileNotFoundError:pass
  return {'available':all(r.get('LoadState')=='loaded'for r in rows),'active':any(r.get('ActiveState')in ('active','activating','deactivating')for r in rows),'updater_busy':busy}
 def start(self,op):S.require(op in UNITS,'update_operation_invalid');S.Systemd().call(['start','--no-block','--',UNITS[op]])
 def run(self,op):
  code,row=self.cli(op)
  if op=='check':return 'checked'
  event=row.get('event')
  S.require(event in ('installed','up-to-date','skip-known-bad','rolled-back','rollback-failed'),'update_reply_invalid')
  S.require(code=={'rolled-back':2,'rollback-failed':3}.get(event,0),'update_reply_invalid');return event

class Controller:
 def __init__(self,*,backend=None,state=STATE,owner=0,boot=boot_id,now=time.time,monotonic=time.monotonic):self.backend=backend or Backend();self.store=Store(state,owner);self.boot=boot;self.now=now;self.monotonic=monotonic
 def status(self):
  current=self.backend.status();record=current.get('state',{});S.require(isinstance(record,dict),'update_reply_invalid');installed=current.get('installed');available=record.get('available')
  if installed is not None:version_key(installed)
  if available is not None:version_key(available)
  newer=bool(available and (installed is None or version_key(available)>version_key(installed)))
  activity=self.backend.activity();job=self.store.read();pending=bool(record.get('pending'));phase=job.get('phase')if job else None
  interrupted=bool(job and phase in ('queued','running')and (job['boot']!=self.boot()or not activity['active']and self.monotonic()-job['requested_mono']>15))
  running=bool(job and phase in ('queued','running')and not interrupted)
  state=('checking'if job['op']=='check'else 'installing')if running else 'busy'if activity['active']or activity['updater_busy']else 'recovery-required'if pending else 'interrupted'if interrupted else job['outcome']if job and phase in ('done','failed')and job['outcome']not in ('checked','installed','up-to-date')else 'failed'if record.get('last_error')else 'available'if newer else 'up-to-date'if available else 'not-checked'
  can_install=(newer and available not in record.get('bad_versions',[])or pending)and activity['available']and not running and not activity['active']and not activity['updater_busy']
  return {'ui':{'installed':installed,'available':available,'has_update':newer,'can_install':bool(can_install),'can_check':activity['available']and not running and not activity['active']and not activity['updater_busy'],
   **self.backend.config(),'last_check':record.get('last_check'),'state':state,'job':job},'os':self.backend.os_status(),'apps':[]}
 def dispatch(self,value):
  S.require(isinstance(value,dict)and set(value)=={'op'}and value['op']in ('status','check','install'),'update_operation_invalid');op=value['op']
  if op=='status':return self.status()
  with self.store.lock()as fd:
   view=self.status()['ui'];S.require(view['can_check'],'update_busy')
   if op=='install':S.require(view['can_install'],'update_not_available')
   try:S.Manager({},state=self.store.path,owner=self.store.owner).rate(fd)
   except UpdateError as error:
    if str(error)=='service_rate_limited':raise UpdateError('update_rate_limited')from None
    raise
   job={'id':os.urandom(16).hex(),'op':op,'boot':self.boot(),'phase':'queued','requested_at':self.now(),'requested_mono':self.monotonic(),'finished_at':None,'outcome':None}
   self.store.write(job);S.Manager({},state=self.store.path,owner=self.store.owner).audit(fd,'ui-update.intent','ui',op)
   try:self.backend.start(op)
   except Exception:
    job.update(phase='failed',finished_at=self.now(),outcome='failed');self.store.write(job);raise UpdateError('update_start_failed')from None
   return {'job':job}
 def worker(self,op):
  S.require(op in UNITS,'update_operation_invalid')
  with self.store.lock():
   job=self.store.read();S.require(job and job['phase']=='queued'and job['op']==op and job['boot']==self.boot(),'update_job_invalid');job['phase']='running';self.store.write(job)
  try:outcome=self.backend.run(op);phase='done'if outcome!='rollback-failed'else 'failed'
  except Exception:outcome='failed';phase='failed'
  with self.store.lock()as fd:
   current=self.store.read();S.require(current and current['id']==job['id'],'update_job_changed')
   job.update(phase=phase,outcome=outcome,finished_at=self.now());self.store.write(job);S.Manager({},state=self.store.path,owner=self.store.owner).audit(fd,'ui-update.result','ui',op,error=None if phase=='done'else outcome)
  return phase=='done'
