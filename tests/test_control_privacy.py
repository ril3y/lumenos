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
 def camera_units(self):return sorted({'camhttp@8080.service','camhttp@8081.service'}|{unit for unit in self.rows if unit.startswith(('camhttp@','lumenos-control-camera@'))})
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
 def test_disable_failure_still_stops_that_unit_and_the_remaining_consumers(self):
  self.backend.fail.add(('disable','lumenos-motion.service'))
  with self.assertRaisesRegex(P.S.ServiceError,'privacy_stop_incomplete'):self.c.set('camera',False)
  self.assertIn(('stop','lumenos-motion.service'),self.backend.calls);self.assertIn(('stop','camhub.service'),self.backend.calls)
 def test_mic_off_stops_wakeword_and_fixed_meter_job(self):
  self.c.set('microphone',False)
  self.assertIn(('stop','lumenos-wakeword.service'),self.backend.calls);self.assertIn(('stop','lumenos-control-mic-test.service'),self.backend.calls)
 def test_fixed_gain_argv_and_strict_percent(self):
  gain=P.Backend()
  with mock.patch.object(gain,'gain',return_value={'available':True,'percent':42}),mock.patch.object(P.subprocess,'run',return_value=mock.Mock(returncode=0))as run:
   self.assertEqual(gain.set_gain(42)['percent'],42);self.assertEqual(run.call_args.args[0],['/usr/bin/amixer','-D','default','sset','Mic Capture Volume','42%'])
   for value in (True,-1,101,'42'):
    with self.assertRaises(P.S.ServiceError):gain.set_gain(value)
   self.assertEqual(run.call_count,1)
 def test_staged_dropins_and_helper_never_offer_a_camera_preview(self):
  stage=load('privacy_staging',BASE/'stage-control.py')
  self.assertIn('etc/systemd/system/camhub.service.d/50-lumenos-privacy.conf',stage.PRIVACY_DROPINS)
  self.assertIn('etc/systemd/system/lumenos-wakeword.service.d/50-lumenos-privacy.conf',stage.PRIVACY_DROPINS)
  self.assertNotIn('privacy-meter-worker.py',stage.FILES)
  helper=load('privacy_helper_test',BASE/'privacy-helper.py')
  for raw in (b'{"op":"camera-preview"}\n',b'{"op":"set","sensor":"camera","allowed":false,"unit":"sshd"}\n',b'{"op":"status","op":"meter"}\n'):
   with self.assertRaises(helper.P.S.ServiceError):helper.decode(raw)
 def test_shared_service_manager_refuses_start_when_master_is_off(self):
  self.c.manager.set_gate(self.registry['presence-cam'],True)
  with self.assertRaisesRegex(P.S.ServiceError,'service_privacy_blocked'):
   self.c.manager.dispatch({'op':'start','id':'presence-cam','policy':P.S.policy_pin(self.registry['presence-cam'])})
  self.assertNotIn(('start','lumenos-presence-cam.service'),self.backend.calls)
 def test_master_and_service_changes_share_the_exact_lock(self):
  import fcntl
  fd,lock=self.c._locked()
  try:
   other=os.open(self.base/'state/lock',os.O_WRONLY)
   try:
    with self.assertRaises(BlockingIOError):fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
   finally:os.close(other)
  finally:os.close(lock);os.close(fd)
 def test_off_still_denies_and_stops_when_audit_storage_is_full(self):
  self.c.set('camera',True)
  with mock.patch.object(self.c.manager,'audit',side_effect=OSError('full')),mock.patch.object(self.c.manager,'rate',side_effect=AssertionError('off must not wait on rate')):
   with self.assertRaisesRegex(P.S.ServiceError,'privacy_stop_incomplete'):self.c.set('camera',False)
  self.assertFalse(self.gates.allowed('camera'));self.assertIn(('stop','camhub.service'),self.backend.calls)
 def test_legacy_camera_instances_are_visible_and_all_stopped(self):
  for unit in ('camhttp@8080.service','camhttp@9000.service'):
   self.backend.rows[unit]={**self.backend.status(unit),'ActiveState':'active','UnitFileState':'enabled'}
  status=self.c.status()['camera'];self.assertTrue(status['in_use_now'])
  self.c.set('camera',False)
  for unit in ('camhttp@8080.service','camhttp@8081.service','camhttp@9000.service'):self.assertIn(('stop',unit),self.backend.calls)
  self.assertFalse(self.c.status()['camera']['in_use_now'])
 def test_deny_gate_is_removed_even_if_the_control_lock_is_untrusted(self):
  self.c.set('camera',True);os.link(self.base/'state/lock',self.base/'state/stray-link')
  with self.assertRaisesRegex(P.S.ServiceError,'privacy_lock_untrusted'):self.c.set('camera',False)
  self.assertFalse(self.gates.allowed('camera'))
 def test_legacy_camera_template_has_both_master_and_unsupported_preview_conditions(self):
  stage=load('privacy_staging_legacy',BASE/'stage-control.py')
  self.assertIn('etc/systemd/system/camhttp@.service.d/50-lumenos-privacy.conf',stage.PRIVACY_DROPINS)
 def test_legacy_discovery_is_fixed_and_rejects_unrelated_units(self):
  backend=P.Backend()
  with mock.patch.object(backend,'call',side_effect=['camhttp@9000.service loaded active running preview\n','camhttp@7777.service enabled enabled\ncamhttp@.service disabled disabled\n','','lumenos-control-camera@.service static -\n'])as call:
   self.assertEqual(backend.camera_units(),['camhttp@7777.service','camhttp@8080.service','camhttp@8081.service','camhttp@9000.service'])
   self.assertEqual([c.args[0][-1]for c in call.call_args_list],['camhttp@*.service']*2+['lumenos-control-camera@*.service']*2)
  with mock.patch.object(backend,'call',return_value='sshd.service loaded active running SSH\n'):
   with self.assertRaisesRegex(P.S.ServiceError,'privacy_camera_discovery_failed'):backend.camera_units()
 def test_owner_camera_view_instances_are_discovered_visible_and_stopped_by_block(self):
  backend=P.Backend();view='lumenos-control-camera@3-1234-0.service'
  with mock.patch.object(backend,'call',side_effect=['','',view+' loaded active running LumenOS owner camera live view\n','lumenos-control-camera@.service static -\n']):
   self.assertEqual(backend.camera_units(),['camhttp@8080.service','camhttp@8081.service',view])
  for other in ('lumenos-control-camera.socket','lumenos-control-camera@.service','lumenos-control-privacy@1-2-0.service','sshd.service'):
   with mock.patch.object(backend,'call',side_effect=['','',other+' loaded active running x\n','']):
    if other=='lumenos-control-camera@.service':self.assertNotIn(other,backend.camera_units())
    else:
     with self.assertRaisesRegex(P.S.ServiceError,'privacy_camera_discovery_failed'):backend.camera_units()
  self.c.set('camera',True)
  # A running instance of the static template: active, and its unit file state is never "disabled".
  self.backend.rows[view]={**self.backend.status(view),'ActiveState':'active','SubState':'running','UnitFileState':'static'}
  status=self.c.status()['camera'];self.assertTrue(status['in_use_now']);self.assertIn(view,[row['unit']for row in status['brokers']])
  old=self.backend.command
  def check(op,unit):self.assertFalse(self.gates.allowed('camera'));return old(op,unit)
  self.backend.command=check;self.c.set('camera',False)
  self.assertIn(('stop',view),self.backend.calls);self.assertNotIn(('disable',view),self.backend.calls)
  self.assertIn(('disable','camhub.service'),self.backend.calls)
  self.assertFalse(self.c.status()['camera']['in_use_now'])
 def test_owner_camera_view_instance_that_will_not_stop_is_an_incomplete_block(self):
  view='lumenos-control-camera@3-1234-0.service';self.c.set('camera',True)
  self.backend.rows[view]={**self.backend.status(view),'ActiveState':'active','UnitFileState':'static'};self.backend.fail.add(('stop',view))
  with self.assertRaisesRegex(P.S.ServiceError,'privacy_stop_incomplete'):self.c.set('camera',False)
  self.assertFalse(self.gates.allowed('camera'));self.assertIn(('stop','camhub.service'),self.backend.calls)
 def test_owner_camera_view_template_is_gated_by_the_camera_master_only(self):
  stage=load('privacy_stage_camera_view',BASE/'stage-control.py');helper=self.base/'arm64';helper.write_bytes(b'\x7fELF\x02\x01'+bytes(12)+(183).to_bytes(2,'little')+bytes(100))
  name='etc/systemd/system/lumenos-control-camera@.service.d/50-lumenos-privacy.conf'
  self.assertIn('lumenos-control-camera@.service',stage.PRIVACY_UNITS['camera']);self.assertEqual(stage.PRIVACY_DROPINS[name],'camera')
  self.assertIn('lumenos-control-camera@.service',stage.UNITS)
  output=self.base/'stage-view';stage.stage(output,helper)
  self.assertEqual((output/name).read_text(),'[Unit]\nConditionPathExists=/etc/lumenos/privacy/camera-allowed\n')
 def test_discovery_failure_is_unknown_and_does_not_skip_known_camera_stops(self):
  with mock.patch.object(self.backend,'camera_units',side_effect=P.S.ServiceError('privacy_camera_discovery_failed')):
   self.assertTrue(self.c.status()['camera']['activity_unknown'])
   with self.assertRaisesRegex(P.S.ServiceError,'privacy_stop_incomplete'):self.c.set('camera',False)
  for unit in ('camhub.service','camhttp@8080.service','camhttp@8081.service'):self.assertIn(('stop',unit),self.backend.calls)
 def test_legacy_preview_dropin_requires_a_separate_gate_never_created_here(self):
  stage=load('privacy_stage_camera_gate',BASE/'stage-control.py');helper=self.base/'arm64';helper.write_bytes(b'\x7fELF\x02\x01'+bytes(12)+(183).to_bytes(2,'little')+bytes(100))
  output=self.base/'stage';rows=stage.stage(output,helper);text=(output/'etc/systemd/system/camhttp@.service.d/50-lumenos-privacy.conf').read_text()
  self.assertIn('ConditionPathExists=/etc/lumenos/privacy/camera-allowed',text);self.assertIn('ConditionPathExists=!/',text)
  self.assertFalse(any(name.endswith('/camera-allowed')for name in rows))
if __name__=='__main__':unittest.main()
