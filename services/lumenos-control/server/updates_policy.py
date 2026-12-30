"""Fixed UI and OS updater operations and durable background-job status.

Root decides everything: which unit runs, which updater (a pinned, held inode), and whether this
boot may take an OS update at all (the A/B layout facts in os_layout()). Callers select a fixed operation; only settings operations carry bounded owner configuration.

A status document is shown against the latest job only when it is that job's own (op_id, which
root hands the updater) or provably newer (same boot and a later CLOCK_MONOTONIC stamp, or this
boot when the job was in an earlier one). Boot identity is the kernel boot_id, never wall time.
"""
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
import unicodedata
from urllib.parse import urlsplit,urlunsplit
spec=importlib.util.spec_from_file_location('update_service_safety',Path(__file__).with_name('service_policy.py'));S=importlib.util.module_from_spec(spec);spec.loader.exec_module(S)
UpdateError=S.ServiceError
UNITS={'check':'lumenos-control-ui-check.service','install':'lumenos-control-ui-install.service',
 'os-check':'lumenos-control-os-check.service','os-install':'lumenos-control-os-install.service'}
SETTINGS_OPS=('settings','settings-automatic','settings-developer')
OPS=('status',)+tuple(UNITS)+SETTINGS_OPS
def request(value):
 S.require(isinstance(value,dict)and isinstance(value.get('op'),str)and value['op']in OPS,'update_operation_invalid')
 op=value['op'];fields={'op'}
 if op=='settings-automatic':fields|={'expected_revision','components'}
 if op=='settings-developer':fields|={'expected_revision','enabled','components'}
 S.require(set(value)==fields,'update_operation_invalid')
 if op in ('settings-automatic','settings-developer'):
  S.require(type(value['expected_revision'])is int and 0<=value['expected_revision']<2**53 and isinstance(value['components'],dict)and set(value['components'])=={'ui','os'},'update_settings_invalid')
  if op=='settings-developer':S.require(type(value['enabled'])is bool,'update_settings_invalid')
 return value
UI_OPS=('check','install');OS_OPS=('os-check','os-install')
LAYOUT='ab-1'
# No root-side fact yet records that U-Boot trial writes and rollback passed hardware tests.
HARDWARE_QUALIFIED=False
BUSY_EXIT=75 # both updaters: the shared mutation lock was held; nothing changed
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


# --- Public status documents (`status --json` of either updater), re-validated before display ---
FIELDS=('schema','component','phase','result','current','available','known_bad','notes','installed_notes','components','file','bytes_done','bytes_total','last_error','last_check','phase_started_at','updated_at','op_id','boot_id','monotonic_ms')
WRITER=('op_id','boot_id','monotonic_ms') # who wrote it: root's judgement input, never sent to the page
PHASES=('idle','checking','available','up_to_date','downloading','verifying','staged','rebooting','trial','committed','failed','rolled_back')
RESULTS=('checked','up-to-date','known-bad','deferred','installed','staged','committed','trial-pending','unhealthy','trial-failed','interrupted','rolled-back','rollback-failed','reboot-refused','error')
IN_PROGRESS=('checking','downloading','verifying','staged','rebooting','trial')
COMPONENT_NAMES=('kernel','rootfs','ui','gpu')
COMPONENT_VERSION=re.compile(r'[0-9A-Za-z][0-9A-Za-z.+~:_-]{0,63}\Z')
def plain(v,limit):
 """One trimmed line of plain text; never markup-interpreted, but bounded and control-free."""
 S.require(isinstance(v,str)and 0<len(v)<=limit and v==v.strip()and not any(unicodedata.category(c)[0]=='C'or unicodedata.category(c)in ('Zl','Zp')for c in v),'update_status_invalid');return v
def notes(v):
 if v is None:return None
 S.require(isinstance(v,dict)and set(v)=={'title','items'}and isinstance(v['items'],list)and len(v['items'])<=20,'update_status_invalid')
 return {'title':plain(v['title'],80),'items':[plain(i,160)for i in v['items']]}
def component_version(v,optional):
 if v is None and optional:return None
 S.require(isinstance(v,str)and COMPONENT_VERSION.match(v),'update_status_invalid');return v
def writer(value):
 S.require(value['op_id']is None or isinstance(value['op_id'],str)and re.fullmatch('[0-9a-f]{32}',value['op_id']),'update_status_invalid')
 S.require(value['boot_id']is None or isinstance(value['boot_id'],str)and re.fullmatch('[0-9a-f-]{36}',value['boot_id']),'update_status_invalid')
 S.require(value['monotonic_ms']is None or type(value['monotonic_ms'])is int and 0<=value['monotonic_ms']<2**53,'update_status_invalid')
 return {k:value[k]for k in WRITER}
def stamp(v):
 S.require(v is None or type(v)is int and 0<=v<2**53,'update_status_invalid');return v
def document(value,component):
 """The validated status document, or UpdateError: nothing unverified reaches the page."""
 S.require(isinstance(value,dict)and set(FIELDS)<=set(value)<=set(FIELDS)|{'reused_bytes','downloaded_bytes','transfer_phase','fallback_reason','policy_fault'}and value['schema']==1 and value['component']==component and value['phase']in PHASES and (value['result']is None or value['result']in RESULTS)and type(value['known_bad'])is bool,'update_status_invalid')
 fault=value.get('policy_fault')
 if fault is not None:
  S.require(component=='os'and isinstance(fault,dict)and set(fault)=={'boot_id','reason','detail'}and fault['reason']=='update_policy_failed'and isinstance(fault['boot_id'],str)and re.fullmatch('[0-9a-f-]{36}',fault['boot_id']),'update_status_invalid')
  plain(fault['detail'],200)
 parts=value['components'];S.require(isinstance(parts,list)and len(parts)<=len(COMPONENT_NAMES),'update_status_invalid')
 for row in parts:S.require(isinstance(row,dict)and set(row)=={'name','from','to'}and row['name']in COMPONENT_NAMES,'update_status_invalid')
 doc={'schema':1,'component':component,'phase':value['phase'],'result':value['result'],'known_bad':value['known_bad'],
  'current':component_version(value['current'],True),'available':component_version(value['available'],True),
  'notes':notes(value['notes']),'installed_notes':notes(value['installed_notes']),
  'components':[{'name':r['name'],'from':component_version(r['from'],True),'to':component_version(r['to'],False)}for r in parts],
  'file':None if value['file']is None else plain(value['file'],128),'last_error':None if value['last_error']is None else plain(value['last_error'],200),**writer(value)}
 if 'policy_fault'in value:doc['policy_fault']=fault
 for key in ('bytes_done','bytes_total','last_check','phase_started_at','updated_at'):doc[key]=stamp(value[key])
 S.require(doc['bytes_done']is None or doc['bytes_total']is None or doc['bytes_done']<=doc['bytes_total'],'update_status_invalid')
 for key in ('reused_bytes','downloaded_bytes','transfer_phase','fallback_reason'):
  if key not in value:continue
  if key in ('reused_bytes','downloaded_bytes'):doc[key]=stamp(value[key])
  elif key=='transfer_phase':
   S.require(value[key]in (None,'preparing','downloading','reusing','verifying','fallback'),'update_status_invalid');doc[key]=value[key]
  else:doc[key]=None if value[key]is None else plain(value[key],160)
 return doc
def newer(available,installed):
 try:return bool(available and (installed is None or version_key(available)>version_key(installed)))
 except UpdateError:return False

class Backend:
 """Root-side facts and the pinned updaters. Every path here is fixed by the image (tests inject)."""
 def __init__(self,*,updater='/usr/local/sbin/lumenos-update',os_updater='/usr/local/sbin/lumenos-os-update',abctl='/usr/local/sbin/lumenos-abctl',os_delta='/usr/local/lib/lumenos-update/os_delta.py',metadata=None,owner=0,
  layout='/usr/share/lumenos/layout',receipt='/run/lumenos-os-update/layout.json',userdata='/lumenos/userdata',cmdline='/proc/cmdline',ui_lock='/var/lib/lumenos-update/lock',
  conf='/etc/lumenos/update.conf',os_defaults='/usr/share/lumenos/update/os-update.conf',locks='/proc/locks',mutation_lock='/run/lumenos-update/mutation.lock',boot=boot_id,mounted=None):
  self.updater=Path(updater);self.os_updater=Path(os_updater);self.abctl=Path(abctl);self.os_delta=Path(os_delta);self.metadata=Path(metadata)if metadata else Path(__file__).with_name('updates-backend.json');self.owner=owner
  self.layout=Path(layout);self.receipt=Path(receipt);self.userdata=Path(userdata);self.cmdline=Path(cmdline);self.ui_lock=Path(ui_lock);self.os_lock=self.userdata/'os-update'/'lock'
  self.conf=Path(conf);self.os_defaults=Path(os_defaults);self.locks=Path(locks);self.mutation_lock=Path(mutation_lock);self.boot=boot;self.mounted=mounted or mount_point
 def read_root(self,path,limit):
  fd=S.directory(path.parent,self.owner)
  try:return S.read_at(fd,path.name,self.owner,limit)
  finally:os.close(fd)
 def pins(self):
  value=S.parse(self.read_root(self.metadata,4096));S.require(isinstance(value,dict)and value.get('schema')==1,'update_backend_mismatch');return value
 def held(self,path,pin):
  """A trusted, pinned script as a held fd (caller closes): never a pathname that can be swapped."""
  S.require(isinstance(pin,dict),'update_backend_unpinned');fd=S.directory(path.parent,self.owner)
  try:file=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=fd)
  finally:os.close(fd)
  try:
   st=os.fstat(file);S.require(stat.S_ISREG(st.st_mode)and st.st_uid==self.owner and st.st_nlink==1 and not st.st_mode&0o022 and 0<st.st_size<=1024*1024,'update_backend_untrusted')
   raw=os.read(file,1024*1024+1);after=os.fstat(file)
   S.require(pin.get('bytes')==len(raw)==st.st_size and pin.get('sha256')==hashlib.sha256(raw).hexdigest()and (st.st_size,st.st_mtime_ns,st.st_ctime_ns)==(after.st_size,after.st_mtime_ns,after.st_ctime_ns),'update_backend_mismatch')
   os.lseek(file,0,os.SEEK_SET);return file
  except BaseException:os.close(file);raise
 def execute(self,main,libs,argv,timeout,codes,op_id=None,input_raw=None):
  # Execute verified held inodes; a module the script loads by path gets its held fd too.
  # op_id is root's own job id (os.urandom): the updater stamps it into every status write.
  fds=(main,*libs.values())
  try:
   S.require(op_id is None or isinstance(op_id,str)and re.fullmatch('[0-9a-f]{32}',op_id),'update_job_invalid')
   S.require(input_raw is None or isinstance(input_raw,bytes)and len(input_raw)<=32768,'update_settings_invalid')
   io={'stdin':subprocess.DEVNULL}if input_raw is None else {'input':input_raw}
   try:r=subprocess.run(['/usr/bin/python3','-I','-B','/proc/self/fd/'+str(main),*argv],**io,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
    env={'PATH':'/usr/bin:/usr/local/sbin','LANG':'C',**{k:'/proc/self/fd/'+str(v)for k,v in libs.items()},**({'LUMENOS_UPDATE_OP_ID':op_id}if op_id else {})},timeout=timeout,pass_fds=fds,close_fds=True)
   except (OSError,subprocess.TimeoutExpired):raise UpdateError('update_command_unavailable')from None
  finally:
   for f in fds:os.close(f)
  S.require(len(r.stdout)<=65536 and r.returncode in codes,'update_command_failed');return r.returncode,r.stdout
 @staticmethod
 def reply(raw):
  # status is pretty JSON, apply/check emit bounded JSON lines.
  try:value=S.parse(raw,65536)
  except UpdateError:
   rows=[S.parse(line,65536)for line in raw.splitlines()if line];S.require(bool(rows),'update_reply_invalid');value=rows[-1]
  S.require(isinstance(value,dict),'update_reply_invalid');return value
 def cli(self,op,op_id=None):
  S.require(op in ('status','status-json','check','install'),'update_operation_invalid')
  argv={'status':['status'],'status-json':['status','--json'],'check':['check'],'install':['apply']}[op]+['--component','ui']+(['--now']if op=='install'else [])
  code,out=self.execute(self.held(self.updater,self.pins()),{},argv,5 if op.startswith('status')else 840,(0,2,3,BUSY_EXIT),op_id);S.require(code!=BUSY_EXIT,'update_busy');return code,self.reply(out)
 def os_cli(self,op,op_id=None):
  S.require(op in ('status-json','check','install'),'update_operation_invalid')
  pins=self.pins();pin=pins.get('os');S.require(isinstance(pin,dict),'update_backend_unpinned');held=[]
  try:
   for path,row in ((self.os_updater,pin.get('updater')),(self.updater,pins),(self.abctl,pin.get('abctl')),(self.os_delta,pin.get('delta'))):held.append(self.held(path,row))
  except BaseException:
   for f in held:os.close(f)
   raise
  argv={'status-json':['status','--json'],'check':['check'],'install':['apply','--now']}[op]
  code,out=self.execute(held[0],{'LUMENOS_UPDATE_LIB':held[1],'LUMENOS_ABCTL_LIB':held[2],'LUMENOS_OS_DELTA_LIB':held[3]},argv,{'status-json':5,'check':840,'install':7000}[op],(0,1,BUSY_EXIT),op_id);S.require(code!=BUSY_EXIT,'update_busy')
  return code,self.reply(out)if op=='status-json'else None
 def settings(self,op='settings',value=None):
  S.require(op in SETTINGS_OPS,'update_operation_invalid')
  raw=None if value is None else json.dumps(value,separators=(',',':')).encode()
  code,out=self.execute(self.held(self.updater,self.pins()),{},[op],15,(0,1,BUSY_EXIT),input_raw=raw)
  row=self.reply(out)
  if code!=0:
   error=row.get('error');S.require(error in ('update_busy','update_settings_conflict','update_developer_manual_only','update_settings_invalid'),'update_command_failed')
   raise UpdateError(error)
  S.require(set(row)=={'schema','automatic','developer','fingerprints','installed_origin'}and type(row['schema'])is int and row['schema']==1
   and all(isinstance(row[k],dict)for k in ('automatic','developer','fingerprints','installed_origin')),'update_reply_invalid')
  return row
 def status(self):return self.cli('status')[1]
 def ui_document(self):return document(self.cli('status-json')[1],'ui')
 def os_document(self):return document(self.os_cli('status-json')[1],'os')
 def values(self,path):
  values={}
  for line in self.read_root(path,8192).decode().splitlines():
   if not line.strip()or line.lstrip().startswith('#'):continue
   key,sep,value=line.partition('=');S.require(bool(sep),'update_config_invalid');values[key.strip()]=value.strip().strip('"')
  return values
 @staticmethod
 def channel(url):
  uri=urlsplit(url or '');S.require(uri.scheme=='https'and bool(uri.hostname)and not uri.username and not uri.password,'update_channel_invalid');return urlunsplit((uri.scheme,uri.netloc,uri.path,'',''))
 def config(self):
  values=self.values(self.conf)
  window=values.get('INSTALL_HOURS','');S.require(window==''or re.fullmatch(r'(?:[01][0-9]|2[0-3])-(?:[01][0-9]|2[0-3])',window),'update_config_invalid')
  return {'channel':self.channel(values.get('UI_CHANNEL_URL')),'install_hours':window}
 def os_config(self):
  # The image default, then the owner config, as lumenos-os-update reads them. Display only.
  values={}
  for path in (self.os_defaults,self.conf):
   try:values.update(self.values(path))
   except FileNotFoundError:pass
  return self.channel(values.get('OS_CHANNEL_URL'))
 def os_release(self):
  # Fixed public metadata only; never source/evaluate os-release as shell.
  try:
   for line in Path('/usr/lib/os-release').read_text().splitlines():
    if line.startswith('VERSION_ID='):return line.split('=',1)[1].strip('"')[:96]or None
  except OSError:pass
  return None
 def os_layout(self):
  """Whether THIS boot is admitted to take an OS update, from root-side facts only:
  the slot image's layout marker, the kernel's slot argument, the pinned updaters, a mounted
  userdata, and boot-ok's receipt for this boot id (it read a valid control block with no trial).
  Never from build claims; a single-root image has no marker and is never admitted.

  Admission is layout linkage for this boot, not hardware qualification: it does not show that
  U-Boot's trial writes and automatic rollback passed hardware tests. hardware_qualified stays
  False until a reviewed root-side qualification fact exists; the page says so."""
  facts={'layout':'single-root','admitted':False,'hardware_qualified':HARDWARE_QUALIFIED,'reason':'single_root','slot':None,'control':None}
  try:marker=self.read_root(self.layout,64)
  except FileNotFoundError:return facts
  except (UpdateError,OSError):marker=b''
  if marker.decode('ascii','replace').strip()!=LAYOUT:facts.update(layout='unknown',reason='layout_unknown');return facts
  facts.update(layout=LAYOUT,reason='layout_unverified')
  try:slots=[w[13:]for w in self.cmdline.read_text().split()if w.startswith('lumenos.slot=')]
  except OSError:return facts
  if len(slots)!=1 or slots[0]not in ('a','b'):return facts
  facts['slot']=slots[0]
  try:
   pins=self.pins();pin=pins.get('os');S.require(isinstance(pin,dict),'update_backend_unpinned')
   for path,row in ((self.os_updater,pin.get('updater')),(self.abctl,pin.get('abctl')),(self.updater,pins),(self.os_delta,pin.get('delta'))):os.close(self.held(path,row))
  except FileNotFoundError:facts['reason']='updater_missing';return facts
  except (UpdateError,OSError):facts['reason']='updater_mismatch';return facts
  if not self.mounted(self.userdata):return facts
  try:value=S.parse(self.read_root(self.receipt,4096),4096)
  except FileNotFoundError:facts['reason']='boot_check_pending';return facts
  except (UpdateError,OSError):return facts
  if not (isinstance(value,dict)and set(value)=={'schema','layout','boot_id','booted','control','written_at'}and value['schema']==1 and value['layout']==LAYOUT):return facts
  if value['boot_id']!=self.boot():facts['reason']='boot_check_pending';return facts
  block=value['control']
  if not (value['booted']==facts['slot']and isinstance(block,dict)and block.get('active')==facts['slot']and block.get('trial')is None and type(block.get('seq'))is int):return facts
  facts.update(admitted=True,reason=None,control={'active':block['active'],'trial':None,'seq':block['seq']});return facts
 def lock_held(self,path):
  """Is an updater's flock held? Read from /proc/locks, never by taking it: a probe that wins the
  lock would make a starting updater (boot-ok's commit included) refuse to run."""
  try:st=os.lstat(path)
  except FileNotFoundError:return False
  key='%02x:%02x:%d'%(os.major(st.st_dev),os.minor(st.st_dev),st.st_ino)
  try:text=self.locks.read_text()
  except OSError:return True # cannot tell: report busy, start nothing
  return any(key in line.split()for line in text.splitlines())
 def activity(self):
  raw=S.Systemd().status_many(list(UNITS.values()));rows={op:raw[unit]for op,unit in UNITS.items()}
  loaded=lambda ops:all(rows[op].get('LoadState')=='loaded'for op in ops)
  return {'available':loaded(UI_OPS),'os_available':loaded(OS_OPS),'active':any(r.get('ActiveState')in ('active','activating','deactivating')for r in rows.values()),
   'updater_busy':self.lock_held(self.ui_lock),'os_busy':self.lock_held(self.os_lock),'mutation_busy':self.lock_held(self.mutation_lock)}
 def start(self,op):S.require(op in UNITS,'update_operation_invalid');S.Systemd().call(['start','--no-block','--',UNITS[op]])
 def run(self,op,op_id=None):
  if op in OS_OPS:
   S.require(self.os_layout()['admitted'],'update_layout_not_admitted')
   code,_=self.os_cli('check'if op=='os-check'else 'install',op_id);S.require(code==0,'update_command_failed')
   if op=='os-check':return 'checked'
   result=self.os_document()['result'];S.require(result in ('staged','reboot-refused','up-to-date','known-bad','deferred','trial-pending'),'update_reply_invalid');return result
  code,row=self.cli(op,op_id)
  if op=='check':return 'checked'
  event=row.get('event')
  S.require(event in ('installed','up-to-date','skip-known-bad','rolled-back','rollback-failed'),'update_reply_invalid')
  S.require(code=={'rolled-back':2,'rollback-failed':3}.get(event,0),'update_reply_invalid');return event
def mount_point(path):
 try:return os.stat(path).st_dev!=os.stat(Path(path).parent).st_dev
 except OSError:return False

class Controller:
 def __init__(self,*,backend=None,state=STATE,owner=0,boot=boot_id,now=time.time,monotonic=time.monotonic):self.backend=backend or Backend();self.store=Store(state,owner);self.boot=boot;self.now=now;self.monotonic=monotonic
 def bind(self,doc,job):
  """How a status document relates to this component's latest job: 'job' (written by it),
  'later' (provably written after it was requested, e.g. by a timer or boot-ok) or None
  (older, or not orderable: a write that failed, a run that never started). Only kernel boot
  ids and CLOCK_MONOTONIC order the two; wall-clock stamps are display only."""
  if job is None:return 'later'
  if doc['op_id']==job['id']:return 'job'
  boot=self.boot()
  if doc['boot_id']is None:return None
  if doc['boot_id']==boot and job['boot']!=boot:return 'later' # this boot came after the job's
  if doc['boot_id']==job['boot']and doc['monotonic_ms']is not None and doc['monotonic_ms']>=int(job['requested_mono']*1000):return 'later'
  return None
 def progress(self,doc,working,job):
  """The status document (without its writer stamps) plus root-side judgements: `this_boot`
  (its boot_id is this boot's), `stale` (an in-progress phase no updater is working on, so it
  will not finish) and `operation`. None when unreadable or when it predates the latest job:
  an earlier operation's result is never shown as this one's."""
  if doc is None:return None
  operation=self.bind(doc,job)
  if operation is None:return None
  this_boot=doc['boot_id']is not None and doc['boot_id']==self.boot()
  # The restart into (or out of) the trial is coming, or root reported that it was refused and
  # the owner must restart: either way no updater is expected to move this document.
  waiting=(doc['phase']in ('staged','rebooting')or doc['result']=='reboot-refused')and this_boot
  view={k:v for k,v in doc.items()if k not in WRITER}
  if 'policy_fault'in view:
   fault=view['policy_fault'];view['policy_fault']={k:fault[k]for k in ('reason','detail')}if fault and fault['boot_id']==self.boot()else None
  return {**view,'this_boot':this_boot,'stale':doc['phase']in IN_PROGRESS and not working and not waiting,'operation':'job'if job is not None and operation=='job'else 'other'}
 def status(self):
  activity=self.backend.activity();job=self.store.read();phase=job.get('phase')if job else None
  interrupted=bool(job and phase in ('queued','running')and (job['boot']!=self.boot()or not activity['active']and self.monotonic()-job['requested_mono']>15))
  running=bool(job and phase in ('queued','running')and not interrupted)
  return {'ui':self.ui_view(job,running,interrupted,activity),'os':self.os_view(job,running,activity),'apps':[]}
 @staticmethod
 def busy(running,activity):
  return bool(running or activity['active']or activity['updater_busy']or activity['os_busy']or activity['mutation_busy'])
 def ui_view(self,job,running,interrupted,activity):
  current=self.backend.status();record=current.get('state',{});S.require(isinstance(record,dict),'update_reply_invalid');installed=current.get('installed');available=record.get('available')
  if installed is not None:version_key(installed)
  if available is not None:version_key(available)
  has=newer(available,installed);mine=job if job and job['op']in UI_OPS else None;pending=bool(record.get('pending'))
  ui_running=bool(running and mine);busy=self.busy(running,activity)
  try:doc=self.backend.ui_document()
  except (UpdateError,OSError):doc=None
  progress=self.progress(doc,ui_running or activity['updater_busy'],mine)
  state=('checking'if mine['op']=='check'else 'installing')if ui_running else 'busy'if busy else 'recovery-required'if pending else 'interrupted'if interrupted and mine else mine['outcome']if mine and mine['phase']in ('done','failed')and mine['outcome']not in ('checked','installed','up-to-date')else 'failed'if record.get('last_error')else 'available'if has else 'up-to-date'if available else 'not-checked'
  can_check=activity['available']and not busy
  can_install=(has and available not in record.get('bad_versions',[])or pending)and can_check
  return {'installed':installed,'available':available,'has_update':has,'can_install':bool(can_install),'can_check':bool(can_check),**self.backend.config(),'last_check':record.get('last_check'),'state':state,'job':mine,
   'progress':progress,'progress_withheld':doc is not None and progress is None}
 def os_view(self,job,running,activity):
  facts=self.backend.os_layout();doc=None;channel=None
  if facts['layout']==LAYOUT:
   try:doc=self.backend.os_document()
   except (UpdateError,OSError):doc=None
   try:channel=self.backend.os_config()
   except (UpdateError,OSError):channel=None
  mine=job if job and job['op']in OS_OPS else None;os_running=bool(running and mine);busy=self.busy(running,activity)
  progress=self.progress(doc,os_running or activity['os_busy'],mine);withheld=doc is not None and progress is None
  # Versions are facts about the slots, whichever run wrote them; the run's phase and result are not.
  installed=doc['current']if doc else None;available=doc['available']if doc else None;has=newer(available,installed)
  phase=progress['phase']if progress else None;this_boot=bool(progress and progress['this_boot'])
  refused=bool(doc and progress and doc['result']=='reboot-refused'and this_boot and phase in ('staged','trial'))
  policy_failed=bool(doc and doc.get('policy_fault')and doc['policy_fault']['boot_id']==self.boot())
  admitted=bool(facts['admitted']and not policy_failed)
  # A trial boot is not admitted until boot-ok decides, yet a refused restart there needs the
  # owner now. A judged unhealthy boot also needs its failure shown before the
  # generic boot-check-pending answer; neither case offers an install.
  boot_failed=bool(doc and progress and this_boot and
                   (phase=='rebooting'and doc['result']=='unhealthy' or phase=='failed'and doc['result']in ('error','unhealthy')))
  if refused and not os_running and not busy:state='restart-needed'
  elif boot_failed and not admitted and not os_running and not busy:state='failed'
  elif policy_failed and phase=='rolled_back':state='rolled-back'
  elif policy_failed:state='failed'
  elif not admitted:state='unavailable'
  elif doc is None:state='status-unavailable'
  elif os_running:state='checking'if mine['op']=='os-check'else 'installing'
  elif busy:state='busy'
  # The last job left no document of its own: say what the job knows, never the older run's result.
  elif withheld:state='busy-refused'if mine['outcome']=='busy-refused'else 'failed'if mine['phase']=='failed'else 'result-unconfirmed'if mine['phase']=='done'else 'interrupted'
  elif progress['stale']:state='stale'
  elif refused:state='restart-needed'
  elif phase in ('staged','rebooting'):state='rebooting'
  elif phase=='committed'and this_boot:state='committed'
  elif phase=='rolled_back'and this_boot:state='rolled-back'
  elif phase=='failed':state='interrupted'if doc['result']=='interrupted'else 'failed'
  elif has and doc['known_bad']:state='known-bad'
  else:state='available'if has else 'up-to-date'if available else 'not-checked'
  can_check=bool(admitted and activity['os_available']and doc is not None and not busy)
  can_install=bool(can_check and has and not doc['known_bad']and doc['phase']not in ('staged','rebooting','trial'))
  return {'layout':facts['layout'],'admitted':admitted,'hardware_qualified':facts['hardware_qualified'],'reason':'update_policy_failed'if policy_failed else facts['reason'],'slot':facts['slot'],'version':installed or self.backend.os_release(),
   'installed':installed,'available':available,'has_update':has,'can_check':can_check,'can_install':can_install,'channel':channel,'last_check':doc['last_check']if doc else None,
   'state':state,'job':mine,'progress':progress,'progress_withheld':withheld}
 def dispatch(self,value):
  request(value);op=value['op']
  if op=='settings':return self.backend.settings()
  if op in SETTINGS_OPS:
   with self.store.lock()as fd:
    job=self.store.read();activity=self.backend.activity()
    S.require(not(job and job['boot']==self.boot()and job['phase']in ('queued','running'))and not any(activity[k]for k in ('active','updater_busy','os_busy','mutation_busy')),'update_busy')
    S.Manager({},state=self.store.path,owner=self.store.owner).audit(fd,'updates.settings.intent','updates',op)
    result=self.backend.settings(op,{k:v for k,v in value.items()if k!='op'})
    S.Manager({},state=self.store.path,owner=self.store.owner).audit(fd,'updates.settings.saved','updates',op)
    return result
  if op=='status':return self.status()
  with self.store.lock()as fd:
   view=self.status()
   if op in OS_OPS:
    row=view['os'];S.require(row['admitted'],'update_layout_not_admitted');S.require(row['state']!='status-unavailable','update_status_unavailable');S.require(row['can_check'],'update_busy')
    if op=='os-install':S.require(row['can_install'],'update_not_available')
   else:
    row=view['ui'];S.require(row['can_check'],'update_busy')
    if op=='install':S.require(row['can_install'],'update_not_available')
   try:S.Manager({},state=self.store.path,owner=self.store.owner).rate(fd)
   except UpdateError as error:
    if str(error)=='service_rate_limited':raise UpdateError('update_rate_limited')from None
    raise
   job={'id':os.urandom(16).hex(),'op':op,'boot':self.boot(),'phase':'queued','requested_at':self.now(),'requested_mono':self.monotonic(),'finished_at':None,'outcome':None}
   self.store.write(job);S.Manager({},state=self.store.path,owner=self.store.owner).audit(fd,'os-update.intent'if op in OS_OPS else 'ui-update.intent','os'if op in OS_OPS else 'ui',op)
   try:self.backend.start(op)
   except Exception:
    job.update(phase='failed',finished_at=self.now(),outcome='failed');self.store.write(job);raise UpdateError('update_start_failed')from None
   return {'job':job}
 def worker(self,op):
  S.require(op in UNITS,'update_operation_invalid')
  with self.store.lock():
   job=self.store.read();S.require(job and job['phase']=='queued'and job['op']==op and job['boot']==self.boot(),'update_job_invalid');job['phase']='running';self.store.write(job)
  try:outcome=self.backend.run(op,job['id']);phase='done'if outcome!='rollback-failed'else 'failed'
  except Exception as error:
   # busy: an automatic update held the shared mutation lock after dispatch; nothing changed.
   outcome={'update_layout_not_admitted':'refused','update_busy':'busy-refused'}.get(str(error),'failed');phase='failed'
  with self.store.lock()as fd:
   current=self.store.read();S.require(current and current['id']==job['id'],'update_job_changed')
   job.update(phase=phase,outcome=outcome,finished_at=self.now());self.store.write(job)
   S.Manager({},state=self.store.path,owner=self.store.owner).audit(fd,'os-update.result'if op in OS_OPS else 'ui-update.result','os'if op in OS_OPS else 'ui',op,error=None if phase=='done'else outcome)
  return phase=='done'
