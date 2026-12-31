"""Root sensor master policy: deny durably before stopping consumers. No preview route."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
spec=importlib.util.spec_from_file_location('privacy_services',Path(__file__).with_name('service_policy.py'));S=importlib.util.module_from_spec(spec);spec.loader.exec_module(S)
SENSORS=('camera','microphone')
CAMHTTP=re.compile(r'camhttp@[A-Za-z0-9_.:@\\-]{1,128}\.service\Z')
LEGACY_CAMERA=('camhttp@8080.service','camhttp@8081.service')
# The owner's live view (camera_view.py): one socket-activated instance per view, named by systemd.
# Block stops whatever instance is running; the template is static, so there is nothing to disable.
CAMERA_VIEW=re.compile(r'lumenos-control-camera@[A-Za-z0-9_.:@\\-]{1,128}\.service\Z')
CAMERA_TEMPLATES=(('camhttp@',CAMHTTP),('lumenos-control-camera@',CAMERA_VIEW))
NO_DISABLE=('lumenos-control-mic-test.service',)
def stop_only(unit):return unit in NO_DISABLE or CAMERA_VIEW.fullmatch(unit)is not None
# lumenos-motion.service is RETIRED (replaced by presence-cam, 2026-12-22) but may remain on upgraded Mirrors:
# Block still stops it. On images without it the unit is not-found and is reported unavailable.
BROKERS={'camera':('camhub.service','lumenos-motion.service'),'microphone':('lumenos-control-mic-test.service',)}

class Backend(S.Systemd):
 def camera_units(self):
  units=set(LEGACY_CAMERA)
  for prefix,pattern in CAMERA_TEMPLATES:
   for op in ('list-units','list-unit-files'):
    text=self.call([op,'--all','--plain','--no-legend','--type=service','--',prefix+'*.service'])
    for line in text.splitlines():
     name=line.split()[0]if line.split()else ''
     if name==prefix+'.service':continue
     S.require(pattern.fullmatch(name)is not None,'privacy_camera_discovery_failed');units.add(name)
  S.require(len(units)<=32,'privacy_camera_discovery_failed');return sorted(units)
 def gain(self):
  try:
   r=subprocess.run(['/usr/bin/amixer','-D','default','sget','Mic Capture Volume'],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=2,env={'PATH':'/usr/bin','LANG':'C'})
  except (OSError,subprocess.TimeoutExpired):return {'available':False,'reason':'not-exposed'}
  text=r.stdout.decode('utf-8','replace')
  values=re.findall(r'Capture\s+[0-9]+\s+\[([0-9]+)%\]',text)
  if r.returncode or len(text)>16384 or 'cvolume'not in text or not values or any(not 0<=int(v)<=100 for v in values):return {'available':False,'reason':'not-exposed'}
  return {'available':True,'percent':int(values[0]),'control':'Mic Capture Volume'}
 def set_gain(self,percent):
  S.require(type(percent)is int and 0<=percent<=100,'privacy_gain_invalid');S.require(self.gain()['available'],'privacy_gain_unavailable')
  try:r=subprocess.run(['/usr/bin/amixer','-D','default','sset','Mic Capture Volume',str(percent)+'%'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2,env={'PATH':'/usr/bin','LANG':'C'})
  except (OSError,subprocess.TimeoutExpired):raise S.ServiceError('privacy_gain_unconfirmed')from None
  actual=self.gain();S.require(r.returncode==0 and actual.get('available')and abs(actual['percent']-percent)<=2,'privacy_gain_unconfirmed');return actual
 def meter(self):
  return {'available':False,'qualified':False,'max_seconds':5,'reason':'protected-indicator-not-ready'}
 def start_meter(self):self.call(['start','--no-block','--','lumenos-control-mic-test.service'])

class Controller:
 def __init__(self,registry,*,backend=None,policy=None,state=Path('/var/lib/lumenos-service-control'),markers=Path('/etc/lumenos/sensors'),owner=0):
  self.registry=registry;self.backend=backend or Backend();self.policy=policy or S.PrivacyPolicy();self.manager=S.Manager(registry,backend=self.backend,state=state,markers=markers,owner=owner,privacy=self.policy)
 def status(self):
  discovery_failed=False
  try:camera_units=self.backend.camera_units()
  except (S.ServiceError,OSError):camera_units=list(LEGACY_CAMERA);discovery_failed=True
  units=list(dict.fromkeys([r['unit']for r in self.registry.values()]+[u for group in BROKERS.values()for u in group]+camera_units))
  try:snapshot=self.backend.status_many(units)if hasattr(self.backend,'status_many')else {}
  except S.ServiceError:snapshot={}
  rows=[self.manager.status(id,snapshot.get(r['unit']))for id,r in self.registry.items()];result={}
  for sensor in SENSORS:
   consumers=[row for row in rows if sensor in row['uses']];brokers=[]
   units=list(BROKERS[sensor])
   if sensor=='camera':
    units+=camera_units
    if discovery_failed:brokers+=[{'unit':prefix+'*.service','active':'unknown','available':False}for prefix,_ in CAMERA_TEMPLATES]
   for unit in dict.fromkeys(units):
    try:live=snapshot[unit]if unit in snapshot else self.backend.status(unit);brokers.append({'unit':unit,'active':live.get('ActiveState','unknown'),'available':live.get('LoadState')=='loaded'})
    except S.ServiceError:brokers.append({'unit':unit,'active':'unknown','available':False})
   result[sensor]={'allowed':self.policy.allowed(sensor),'services':consumers,'brokers':brokers,
    'in_use_now':any(row['active']in ('active','activating','deactivating')for row in consumers+brokers),
    'activity_unknown':any(row['active']=='unknown'for row in consumers+brokers),'hardware_verified':False,'status_basis':'registered-services-and-fixed-brokers'}
  result['microphone'].update(gain=self.backend.gain(),meter=self.backend.meter())
  return result
 def _locked(self):
  self.manager._directories();fd=S.directory(self.manager.state,self.manager.owner);file=os.open('lock',os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
  try:
   st=os.fstat(file);S.require(stat.S_ISREG(st.st_mode)and st.st_uid==self.manager.owner and st.st_nlink==1 and not st.st_mode&0o077,'privacy_lock_untrusted');fcntl.flock(file,fcntl.LOCK_EX)
   return fd,file
  except BaseException:os.close(file);os.close(fd);raise
 def set(self,sensor,allowed):
  S.require(sensor in SENSORS and type(allowed)is bool,'privacy_fields_invalid')
  if not allowed:
   # Emergency deny does not depend on an unrelated control-lock trust check.
   # Repeat after acquiring the lock, so an in-flight Allow cannot win the race.
   try:self.policy.set(sensor,False)
   except (S.ServiceError,OSError):pass
  fd,file=self._locked()
  try:
   failed=[]
   if allowed:
    self.manager.rate(fd);self.manager.audit(fd,'privacy.intent',sensor,'allow');self.policy.set(sensor,True)
   else:
    # Blocking is a safety action: deny/stop still runs if audit storage is full,
    # and is never delayed by the rate budget used for enabling sensors.
    try:self.policy.set(sensor,False)
    except (S.ServiceError,OSError):failed.append('policy')
    try:self.manager.audit(fd,'privacy.intent',sensor,'block')
    except (S.ServiceError,OSError):failed.append('audit')
   if not allowed:
    units=[row['unit']for row in self.registry.values()if sensor in row['uses']]+list(BROKERS[sensor])
    if sensor=='camera':
     try:units+=self.backend.camera_units()
     except (S.ServiceError,OSError):units+=list(LEGACY_CAMERA);failed.append('camera-discovery')
    for unit in dict.fromkeys(units):
     try:
      live=self.backend.status(unit)
      if live.get('LoadState')=='loaded':
       if not stop_only(unit):
        try:self.backend.command('disable',unit)
        except (S.ServiceError,OSError):failed.append(unit)
       self.backend.command('stop',unit);after=self.backend.status(unit)
       S.require(after.get('ActiveState')in ('inactive','failed')and (stop_only(unit)or after.get('UnitFileState')in ('disabled','static','masked')),'privacy_stop_incomplete')
     except (S.ServiceError,OSError):failed.append(unit)
    for row in self.registry.values():
     if sensor in row['uses']:
      try:self.manager.set_gate(row,False)
      except (S.ServiceError,OSError):failed.append(row['unit'])
   try:self.manager.audit(fd,'privacy.result',sensor,'allow'if allowed else 'block',error='privacy_stop_incomplete'if failed else None)
   except (S.ServiceError,OSError):failed.append('audit')
   S.require(not failed,'privacy_stop_incomplete');return self.status()
  finally:os.close(file);os.close(fd)
 def start_meter(self):
  fd,file=self._locked()
  try:
   S.require(self.policy.allowed('microphone'),'privacy_microphone_blocked');meter=self.backend.meter();S.require(meter.get('available'),'privacy_meter_unavailable')
   self.manager.rate(fd);self.manager.audit(fd,'privacy.meter','microphone','test');self.backend.start_meter();return {'queued':True,'max_seconds':5}
  finally:os.close(file);os.close(fd)
 def set_gain(self,percent):
  fd,file=self._locked()
  try:
   S.require(self.policy.allowed('microphone'),'privacy_microphone_blocked');self.manager.rate(fd);self.manager.audit(fd,'privacy.gain','microphone','set')
   return self.backend.set_gain(percent)
  finally:os.close(file);os.close(fd)
