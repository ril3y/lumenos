"""Fixed UI-update jobs and passive status. Fakes only: no host update/systemd/network."""
import importlib.util
import hashlib,json,subprocess
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
P=load('updates_policy_test',BASE/'updates_policy.py')
class Backend:
 def __init__(self):self.calls=[];self.active=False;self.busy=False;self.result='installed';self.available='0.4.0';self.installed='0.4.0-dev.1';self.record={}
 def status(self):return {'installed':self.installed,'state':dict(self.record)}
 def config(self):return {'channel':'https://example.test/ui-stable.json','install_hours':'02-05'}
 def os_status(self):return {'slot':None,'version':'test','available':None,'qualified':False}
 def activity(self):return {'available':True,'active':self.active,'updater_busy':self.busy}
 def start(self,op):self.calls.append(('start',op));self.active=True
 def run(self,op):
  self.calls.append(('run',op))
  if op=='check':self.record.update(available=self.available,last_check=2000000000);return 'checked'
  if self.result=='installed':self.installed=self.available
  return self.result
class Updates(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name);self.backend=Backend()
  original=P.S.directory
  def directory(path,owner=0,create=False):
   path=Path(path)
   if path!=self.base and self.base not in path.parents:return original(path,owner,create)
   if create:path.mkdir(mode=0o700,exist_ok=True)
   return os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
  patch=mock.patch.object(P.S,'directory',directory);patch.start();self.addCleanup(patch.stop)
  self.c=P.Controller(backend=self.backend,state=self.base/'state',owner=os.getuid(),boot=lambda:'test-boot',now=lambda:2000000000.)
 def test_status_is_passive_and_older_channel_is_not_an_update(self):
  self.backend.record={'available':'0.1.0','last_check':1999999000}
  state=self.c.status();self.assertFalse(state['ui']['has_update']);self.assertEqual(state['ui']['state'],'up-to-date');self.assertEqual(state['apps'],[]);self.assertFalse(state['os']['qualified']);self.assertEqual(self.backend.calls,[])
 def test_check_is_queued_once_and_completion_persists(self):
  result=self.c.dispatch({'op':'check'});self.assertEqual(result['job']['phase'],'queued');self.assertEqual(self.backend.calls,[('start','check')]);self.assertEqual(self.c.status()['ui']['state'],'checking')
  with self.assertRaisesRegex(P.UpdateError,'update_busy'):self.c.dispatch({'op':'install'})
  self.c.worker('check');self.backend.active=False;state=self.c.status();self.assertTrue(state['ui']['has_update']);self.assertEqual(state['ui']['last_check'],2000000000)
 def test_install_uses_fixed_operation_and_reports_rollback(self):
  self.backend.record={'available':'0.4.0'};self.c.dispatch({'op':'install'});self.backend.result='rolled-back';self.c.worker('install');self.backend.active=False
  self.assertEqual(self.c.status()['ui']['state'],'rolled-back');self.assertIn(('run','install'),self.backend.calls)
 def test_arbitrary_components_urls_os_and_rollback_have_no_route(self):
  for request in ({'op':'os-install'},{'op':'rollback'},{'op':'check','url':'https://example.test'},{'op':'install','component':'os'}):
   with self.assertRaises(P.UpdateError):self.c.dispatch(request)
  self.assertEqual(self.backend.calls,[])
 def test_job_is_interrupted_on_reboot_and_does_not_stay_running(self):
  self.c.dispatch({'op':'check'});self.backend.active=False;self.c.boot=lambda:'other-boot'
  self.assertEqual(self.c.status()['ui']['state'],'interrupted')
 def test_timer_lock_and_known_bad_disable_install(self):
  self.backend.busy=True
  with self.assertRaisesRegex(P.UpdateError,'update_busy'):self.c.dispatch({'op':'check'})
  self.backend.busy=False;self.backend.record={'available':'0.4.0','bad_versions':['0.4.0']}
  self.assertFalse(self.c.status()['ui']['can_install'])
 def test_numeric_prerelease_comparison_never_offers_a_downgrade(self):
  self.backend.installed='0.4.0-dev.10';self.backend.record={'available':'0.4.0-dev.2'}
  self.assertFalse(self.c.status()['ui']['has_update'])
 def test_dead_job_detection_uses_monotonic_time_not_wall_clock(self):
  tick=[1000.];self.c.monotonic=lambda:tick[0];self.c.dispatch({'op':'check'});self.backend.active=False
  self.c.now=lambda:1.;tick[0]+=16
  self.assertEqual(self.c.status()['ui']['state'],'interrupted')
 def test_backend_executes_only_verified_held_updater_and_refuses_tamper(self):
  updater=self.base/'updater';updater.write_bytes(b'# synthetic updater\n');updater.chmod(0o644)
  manifest=self.base/'backend.json';manifest.write_text(json.dumps({'schema':1,'bytes':updater.stat().st_size,'sha256':hashlib.sha256(updater.read_bytes()).hexdigest()}));manifest.chmod(0o644)
  backend=P.Backend(updater=updater,metadata=manifest,owner=os.getuid());seen=[]
  def run(args,**kw):
   self.assertEqual(args[:2],['/usr/bin/python3','-I']);self.assertEqual(args[3:],['status','--component','ui']);self.assertFalse(kw.get('shell',False));seen.append(kw['pass_fds'][0]);self.assertEqual(Path(args[2]).read_bytes(),updater.read_bytes());return subprocess.CompletedProcess(args,0,b'{"installed":null,"state":{}}',b'')
  with mock.patch.object(P.subprocess,'run',side_effect=run):self.assertIsNone(backend.status()['installed'])
  with self.assertRaises(OSError):os.fstat(seen[0])
  updater.write_bytes(b'# changed updater\n')
  with mock.patch.object(P.subprocess,'run')as command:
   with self.assertRaisesRegex(P.UpdateError,'update_backend_mismatch'):backend.status()
   command.assert_not_called()
 def test_peer_and_protocol_reject_untrusted_uid_and_extra_fields(self):
  H=load('updates_helper_test',BASE/'update-helper.py');self.assertFalse(H.peer_allowed(0,1000));self.assertTrue(H.peer_allowed(1000,1000))
  for value in (b'{"op":"check","op":"install"}\n',b'{"op":"check","url":"x"}\n',b'{}\n',b'x'*1025):
   with self.assertRaises(H.P.UpdateError):H.decode(value)
if __name__=='__main__':unittest.main()
