"""One face-schedule power decision for the dimmer and renderer.

This module neither opens a camera nor writes a backlight. Missing/stale output
means the dimmer's existing policy applies. Only stored face rules affect power.
"""
import asyncio
import copy
import errno
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat

PATH=Path('/run/lumenos-control/face-sleep.json')
MAX_AGE_MS=3000
BOOT_RE=re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
FIELDS={'schema','boot_id','generation','seq','mono_ms','valid_for_ms','active','asleep','page','why','wake','mode'}
SCHEMA={'type':'object','additionalProperties':False,'required':sorted(FIELDS),'properties':{
    'schema':{'type':'integer','const':1},'boot_id':{'type':'string','pattern':'^'+BOOT_RE.pattern+'$'},
    'generation':{'type':'string','pattern':'^[0-9a-f]{32}$'},'seq':{'type':'integer','minimum':1,'maximum':2**53-1},
    'mono_ms':{'type':'integer','minimum':0,'maximum':2**53-1},'valid_for_ms':{'type':'integer','const':MAX_AGE_MS},
    'active':{'type':'boolean'},'asleep':{'type':'boolean'},'page':{'type':'string','pattern':'^[a-z][a-z0-9-]{0,23}$'},
    'why':{'enum':['sleep','motion','window','home','clock']},'wake':{'enum':['none','motion']},'mode':{'enum':['pass','off','full']}},
    'oneOf':[
        {'properties':{'active':{'const':False},'asleep':{'const':False},'mode':{'const':'pass'},'wake':{'const':'none'},'why':{'enum':['motion','window','home','clock']}}},
        {'properties':{'active':{'const':True},'asleep':{'const':True},'mode':{'const':'off'},'wake':{'const':'none'},'why':{'const':'sleep'}}},
        {'properties':{'active':{'const':True},'asleep':{'const':False},'mode':{'const':'full'},'wake':{'const':'motion'},'why':{'enum':['motion','window','home']}}}],
    'description':'Control-owned intended face power policy, never a hardware-write receipt. Exact fields; root/control-owned non-writable ancestors, no symlinks, current kernel boot_id and kernel monotonic age 0..3000ms required by consumers. Missing/stale/invalid => existing dim policy (mode pass). Same generation/seq never extends freshness; refuse already retired generations after a generation change. See server/README.md Face schedule and backlight.'}


def validate(value):
    """Pure producer/fixture validation; consumers also check owner, boot and freshness."""
    def require(ok):
        if not ok:raise ValueError('face_sleep_invalid')
    require(isinstance(value,dict)and set(value)==FIELDS)
    require(type(value['schema'])is int and value['schema']==1)
    require(isinstance(value['boot_id'],str)and BOOT_RE.fullmatch(value['boot_id'])is not None)
    require(isinstance(value['generation'],str)and re.fullmatch('[0-9a-f]{32}',value['generation'])is not None)
    for key,low,high in (('seq',1,2**53-1),('mono_ms',0,2**53-1),('valid_for_ms',MAX_AGE_MS,MAX_AGE_MS)):
        require(type(value[key])is int and low<=value[key]<=high)
    require(type(value['active'])is bool and type(value['asleep'])is bool)
    require(isinstance(value['page'],str)and re.fullmatch('[a-z][a-z0-9-]{0,23}',value['page'])is not None)
    require(value['why']in ('sleep','motion','window','home','clock')and value['wake']in ('none','motion')and value['mode']in ('pass','off','full'))
    if not value['active']:
        require(not value['asleep']and value['mode']=='pass'and value['wake']=='none'and value['why']!='sleep')
    elif value['asleep']:
        require(value['mode']=='off'and value['why']=='sleep'and value['wake']=='none')
    else:
        require(value['mode']=='full'and value['wake']=='motion'and value['why']not in ('clock','sleep'))
    return value


def directory(path,*,trust_root,owners):
    """Held no-follow ancestor walk. The test root is explicit; production starts at /."""
    path,trust_root=Path(path),Path(trust_root)
    if not path.is_absolute()or '..'in path.parts or not path.is_relative_to(trust_root):raise ValueError('feed_path_untrusted')
    fd=os.open(trust_root,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        for part in (None,*path.relative_to(trust_root).parts):
            if part is not None:
                child=os.open(part,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
                os.close(fd);fd=child
            info=os.fstat(fd)
            if info.st_uid not in owners or info.st_mode&0o022:raise ValueError('feed_ancestor_untrusted')
        result=fd;fd=None;return result
    finally:
        if fd is not None:os.close(fd)


def trusted_read(path,*,trust_root=Path('/'),owners=frozenset({0}),limit=4096):
    path=Path(path);parent=directory(path.parent,trust_root=trust_root,owners=owners)
    try:fd=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=parent)
    finally:os.close(parent)
    try:
        info=os.fstat(fd)
        if not(stat.S_ISREG(info.st_mode)and info.st_uid in owners and not info.st_mode&0o022 and info.st_nlink==1 and 0<info.st_size<=limit):raise ValueError('feed_file_untrusted')
        raw=os.read(fd,limit+1);after=os.fstat(fd)
        if len(raw)!=info.st_size or (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):raise ValueError('feed_changed')
        return raw
    finally:os.close(fd)


class Presence:
    """Installed scalar activity contract, never UI awake or diagnostic score frames.

    Anchor each distinct epoch event to monotonic ONCE. Polling the same event or
    a wall-clock step must not manufacture fresh motion or extend a hold.
    """
    def __init__(self,presence=Path('/run/lumenos/presence'),health=Path('/run/lumenos/presence-health'),*,trust_root=Path('/'),owner=0,generation):
        self.presence,self.health=Path(presence),Path(health)
        self.trust_root,self.owner,self.generation=trust_root,owner,generation
        self.event=None;self.anchor=None
    def read(self,wall,mono):
        unknown={'state':'unknown','generation':self.generation,'monoS':mono}
        try:
            def scalar(path):
                raw=trusted_read(path,trust_root=self.trust_root,owners={self.owner},limit=128)
                if re.fullmatch(rb'[0-9]+(?:\.[0-9]+)?\n?',raw)is None:raise ValueError('presence_scalar')
                value=float(raw)
                if not math.isfinite(value):raise ValueError('presence_scalar')
                return value
            heartbeat=scalar(self.health)
            if not 0<=mono-heartbeat<=5:return unknown
            event=scalar(self.presence)
            if event!=self.event:
                if event>wall+1:return unknown
                self.event=event;self.anchor=mono-max(0.,wall-event)
            return {'state':'present','generation':self.generation,'monoS':mono,'eventMonoS':self.anchor}
        except (OSError,ValueError,OverflowError):return unknown


class FaceSleep:
    def __init__(self,control,*,face,boot_id=None,presence=None):
        self.control,self.face=control,face
        try:self.boot_id=boot_id or Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        except OSError:self.boot_id=None
        self.reader=Presence(generation=control.generation)
        self.presence=presence or (lambda:self.reader.read(control._utc(),control.clock()))
        self.latch=None;self.hold=None;self.seq=0;self.last=None
    def local(self,t):
        return dict(self.face.local_time(t['epochS'],t['tz']),clockValid=t['clockValid'])
    def sample(self):
        mono=self.control.clock();_,face=self.control.stored_face();local=self.local(self.control.mirror_time())
        # Recompute an existing event's deadline on a hold edit, even if the
        # source is now unknown. Unrelated page/window edits must not erase it.
        hold=face['rules']['motion']['holdS']
        if hold!=self.hold:
            self.hold=hold
            if self.latch:
                self.latch=dict(self.latch,deadlineMonoS=self.latch['eventMonoS']+hold)
                if self.latch['deadlineMonoS']<=mono:self.latch=None
        resolved=self.face.active_page(face,local,self.presence(),self.latch)
        self.latch=resolved['nextLatch'];sleep=face['rules']['sleep']
        active=bool(local['clockValid']and sleep['enabled']and self.face.contains(sleep,local['day'],local['minute']))
        asleep=bool(active and resolved['asleep']);wake='motion'if active and not asleep else 'none'
        self.seq+=1
        return validate({'schema':1,'boot_id':self.boot_id,'generation':self.control.generation,'seq':self.seq,
                         'mono_ms':math.floor(mono*1000),'valid_for_ms':MAX_AGE_MS,'active':active,'asleep':asleep,
                         'page':resolved['page'],'why':resolved['why'],'wake':wake,'mode':('off'if asleep else 'full')if active else 'pass'})
    def published(self,value):self.last=copy.deepcopy(value)
    def sleeping(self):
        """True only while a fresh publication says the Sleep window has the screen off (mode off)."""
        now=self.current();return now is not None and now['mode']=='off'
    def current(self):
        if self.last is None or not 0<=self.control.clock()*1000-self.last['mono_ms']<=MAX_AGE_MS:return None
        return copy.deepcopy(self.last)


class AtomicFeed:
    def __init__(self,path=PATH,*,trust_root=Path('/'),generation):
        self.path=Path(path);self.trust_root=Path(trust_root);self.generation=generation
    def write(self,value):
        raw=(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode()
        if len(raw)>4096:raise ValueError('face_sleep_too_large')
        parent=directory(self.path.parent,trust_root=self.trust_root,owners={0,os.getuid()})
        name='.face-sleep-'+secrets.token_hex(12)
        try:
            try:
                info=os.stat(self.path.name,dir_fd=parent,follow_symlinks=False)
                if not(stat.S_ISREG(info.st_mode)and info.st_uid==os.getuid()and info.st_nlink==1 and not info.st_mode&0o022):raise ValueError('face_sleep_target_untrusted')
            except FileNotFoundError:pass
            fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=parent)
            try:
                view=memoryview(raw)
                while view:
                    count=os.write(fd,view)
                    if count<=0:raise OSError('short feed write')
                    view=view[count:]
                os.fchmod(fd,0o644)
            finally:os.close(fd)
            os.replace(name,self.path.name,src_dir_fd=parent,dst_dir_fd=parent)
        finally:
            try:
                try:os.unlink(name,dir_fd=parent)
                except FileNotFoundError:pass
            finally:os.close(parent)
    def clear(self):
        try:
            raw=trusted_read(self.path,trust_root=self.trust_root,owners={os.getuid()})
            if json.loads(raw).get('generation')!=self.generation:return
            parent=directory(self.path.parent,trust_root=self.trust_root,owners={0,os.getuid()})
            try:os.unlink(self.path.name,dir_fd=parent)
            finally:os.close(parent)
        except (OSError,ValueError,AttributeError):pass # old/invalid files expire, never broaden cleanup


def failure_reason(error):
    """Stable journal codes only; never log a path, document or credential value."""
    known={'face_sleep_invalid','feed_path_untrusted','feed_ancestor_untrusted','feed_file_untrusted','feed_changed','face_sleep_too_large','face_sleep_target_untrusted'}
    if isinstance(error,ValueError)and str(error)in known:return str(error)
    if isinstance(error,OSError):return 'io_'+errno.errorcode.get(error.errno,'failed').lower()
    return 'unexpected'


async def publish(control,*,path=PATH,trust_root=Path('/'),sleep=asyncio.sleep):
    """Independent one-second tmpfs heartbeat; producer loss expires in three seconds."""
    output=AtomicFeed(path,trust_root=trust_root,generation=control.generation);failed=False
    try:
        while True:
            phase='sample'
            try:
                value=control.face_sleep.sample();phase='write';output.write(value);phase='record';control.face_sleep.published(value);failed=False
            except Exception as error:
                control.face_sleep.last=None;output.clear()
                if not failed:print('lumenos-control: face sleep feed unavailable: '+phase+'/'+failure_reason(error)+' ('+type(error).__name__+')',flush=True)
                failed=True
            await sleep(1)
    finally:control.face_sleep.last=None;output.clear()
