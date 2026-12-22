"""Sensor master gates with fake services; no camera/microphone/systemd actions."""
import importlib.util,json,os
from pathlib import Path
import tempfile,unittest
from unittest import mock
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
P=load('privacy_under_test',BASE/'privacy_policy.py')
class Backend:
 def __init__(self):self.rows={};self.calls=[];self.fail=set()
 def status(self,unit):return dict(self.rows.get(unit,{'LoadState':'loaded','ActiveState':'inactive','SubState':'dead','UnitFileState':'disabled','ActiveEnterTimestamp':'','ExecMainStatus':'0','NRestarts':'0'}))
 def command(self,op,unit):
  self.calls.append((op,unit))
  if (op,unit)in self.fail:raise P.S.ServiceError('service_command_failed')
  r=self.rows.setdefault(unit,self.status(unit))
  if op=='stop':r.update(ActiveState='inactive',SubState='dead')
  if op=='disable':r['UnitFileState']='disabled'
 def gain(self):return {'available':False,'reason':'not-exposed'}
 def meter(self):return {'available':False,'reason':'protected-indicator-unavailable'}
class Privacy(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name)
  original=P.S.directory
  def directory(path,owner=0,create=False):
   path=Path(path)
   if path!=self.base and self.base not in path.parents:return original(path,owner,create)
   if create:path.mkdir(mode=0o700,exist_ok=True)
   return os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
  patch=mock.patch.object(P.S,'directory',directory);patch.start();self.addCleanup(patch.stop)
  self.registry={p.stem:json.loads(p.read_text())for p in (BASE/'services').glob('*.json')};self.backend=Backend()
  self.gates=P.S.PrivacyPolicy(self.base/'privacy',owner=os.getuid())
  self.c=P.Controller(self.registry,backend=self.backend,policy=self.gates,state=self.base/'state',markers=self.base/'markers',owner=os.getuid())
 def test_default_off_persists_and_on_does_not_start_services(self):
  self.assertFalse(self.c.status()['camera']['allowed']);self.c.set('camera',True)
  self.assertTrue(P.S.PrivacyPolicy(self.base/'privacy',owner=os.getuid()).allowed('camera'));self.assertEqual(self.backend.calls,[])
 def test_off_denies_before_stopping_every_camera_consumer_and_hub(self):
  self.c.set('camera',True)
  for unit in ('lumenos-motion.service','lumenos-presence-cam.service','lumenos-lightsensor.service','camhub.service'):self.backend.rows[unit]={**self.backend.status(unit),'ActiveState':'active','UnitFileState':'enabled'}
  old=self.backend.command
  def check(op,unit):self.assertFalse(self.gates.allowed('camera'));return old(op,unit)
  self.backend.command=check;self.c.set('camera',False)
  for unit in ('lumenos-motion.service','lumenos-presence-cam.service','lumenos-lightsensor.service','camhub.service'):self.assertIn(('stop',unit),self.backend.calls)
  self.assertFalse(self.c.status()['camera']['in_use_now'])
 def test_failed_stop_keeps_block_and_attempts_remaining_services(self):
  self.c.set('camera',True);self.backend.rows['lumenos-motion.service']={**self.backend.status('lumenos-motion.service'),'ActiveState':'active'};self.backend.fail.add(('stop','lumenos-motion.service'))
  with self.assertRaisesRegex(P.S.ServiceError,'privacy_stop_incomplete'):self.c.set('camera',False)
  self.assertFalse(self.gates.allowed('camera'));self.assertTrue(self.c.status()['camera']['in_use_now']);self.assertIn(('stop','camhub.service'),self.backend.calls)
 def test_unregistered_units_and_unknown_sensors_cannot_be_selected(self):
  with self.assertRaises(P.S.ServiceError):self.c.set('ssh',False)
  self.assertEqual(self.backend.calls,[])
 def test_mic_meter_unavailable_without_protected_indicator(self):
  self.c.set('microphone',True)
  with self.assertRaisesRegex(P.S.ServiceError,'privacy_meter_unavailable'):self.c.start_meter()
 def test_allowed_gate_symlinks_are_not_authority(self):
  folder=self.base/'privacy';folder.mkdir();other=self.base/'fake';other.write_bytes(b'allowed\n');(folder/'camera-allowed').symlink_to(other)
  self.assertFalse(self.gates.allowed('camera'))
if __name__=='__main__':unittest.main()
