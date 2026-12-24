"""Fixed UI and OS update jobs and passive status. Fakes only: no host update/systemd/network/device."""
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
P=load('updates_policy_test',BASE/'updates_policy.py')
BOOTED_AT=1999990000
def doc(component,**fields):
 d={k:None for k in P.FIELDS};d.update(schema=1,component=component,phase='idle',known_bad=False,components=[]);d.update(fields);return d
class Backend:
 """Controller fake: every root fact is a plain attribute."""
 def __init__(self):
  self.calls=[];self.active=False;self.busy=False;self.os_busy=False;self.result='installed';self.available='0.4.0';self.installed='0.4.0-dev.1';self.record={}
  self.layout={'layout':'single-root','qualified':False,'reason':'single_root','slot':None,'control':None};self.os_doc=None;self.ui_doc=doc('ui');self.os_result='staged'
 def status(self):return {'installed':self.installed,'state':dict(self.record)}
 def ui_document(self):
  if self.ui_doc is None:raise P.UpdateError('update_command_failed')
  return P.document(self.ui_doc,'ui')
 def os_document(self):
  if self.os_doc is None:raise P.UpdateError('update_command_failed')
  return P.document(self.os_doc,'os')
 def config(self):return {'channel':'https://example.test/ui-stable.json','install_hours':'02-05'}
 def os_config(self):return 'https://example.test/image-stable.json'
 def os_release(self):return 'test'
 def os_layout(self):return dict(self.layout)
 def booted_at(self):return BOOTED_AT
 def activity(self):return {'available':True,'os_available':True,'active':self.active,'updater_busy':self.busy,'os_busy':self.os_busy}
 def start(self,op):self.calls.append(('start',op));self.active=True
 def run(self,op):
  self.calls.append(('run',op))
  if op=='os-install':
   if not self.layout['qualified']:raise P.UpdateError('update_layout_unqualified')
   return self.os_result
  if op=='check':self.record.update(available=self.available,last_check=2000000000);return 'checked'
  if self.result=='installed':self.installed=self.available
  return self.result
 def ab(self,qualified=True,**fields):
  self.layout={'layout':'ab-1','qualified':qualified,'reason':None if qualified else 'boot_check_pending','slot':'a','control':{'active':'a','trial':None,'seq':4}if qualified else None}
  self.os_doc=doc('os',**{'phase':'available','current':'1.0.0','available':'1.1.0','last_check':BOOTED_AT+5,'updated_at':BOOTED_AT+5,'notes':{'title':'Kernel 6.18.3','items':['Wi-Fi reconnects after sleep']},
   'components':[{'name':'kernel','from':'6.18.2','to':'6.18.3'},{'name':'ui','from':None,'to':'1.4.0'}],**fields})
class Fixture(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name)
  original=P.S.directory
  def directory(path,owner=0,create=False):
   path=Path(path)
   if path!=self.base and self.base not in path.parents:return original(path,owner,create)
   if create:path.mkdir(mode=0o700,exist_ok=True)
   return os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
  patch=mock.patch.object(P.S,'directory',directory);patch.start();self.addCleanup(patch.stop)
class Jobs(Fixture):
 def setUp(self):
  super().setUp();self.backend=Backend()
  self.c=P.Controller(backend=self.backend,state=self.base/'state',owner=os.getuid(),boot=lambda:'test-boot',now=lambda:2000000000.)
class Updates(Jobs):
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
 def test_arbitrary_components_urls_and_rollback_have_no_operation(self):
  for request in ({'op':'rollback'},{'op':'os-apply'},{'op':'check','url':'https://example.test'},{'op':'install','component':'os'},{'op':'os-install','unit':'reboot.target'},{'op':'os-check','channel':'x'}):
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
 def test_ui_progress_document_is_passed_through_and_marked(self):
  self.backend.record={'available':'0.4.0'};self.backend.ui_doc=doc('ui',phase='downloading',current='0.4.0-dev.1',available='0.4.0',file='ui.tar.gz',bytes_done=5,bytes_total=10,updated_at=BOOTED_AT+9,notes={'title':'Calmer clock','items':['<b>bold</b> stays text']},components=[{'name':'ui','from':'0.4.0-dev.1','to':'0.4.0'}])
  self.backend.busy=True;p=self.c.status()['ui']['progress']
  self.assertEqual((p['phase'],p['bytes_done'],p['bytes_total'],p['stale'],p['this_boot']),('downloading',5,10,False,True));self.assertEqual(p['notes']['items'],['<b>bold</b> stays text'])
  self.backend.busy=False;self.assertTrue(self.c.status()['ui']['progress']['stale'],'no updater is working on it')
  self.backend.ui_doc=None;self.assertIsNone(self.c.status()['ui']['progress'],'an unreadable status document is shown as unavailable')

class OsUpdates(Jobs):
 """OS admission and display. The fake's facts stand in for Backend.os_layout() (tested below)."""
 def test_single_root_is_reported_and_every_os_mutation_refused(self):
  os_=self.c.status()['os'];self.assertEqual((os_['layout'],os_['reason'],os_['state'],os_['can_check'],os_['can_install']),('single-root','single_root','unavailable',False,False))
  for op in ('os-check','os-install'):
   with self.assertRaisesRegex(P.UpdateError,'update_layout_unqualified'):self.c.dispatch({'op':op})
  self.assertEqual(self.backend.calls,[])
 def test_unconfirmed_ab_layout_is_refused_until_boot_ok_receipt(self):
  self.backend.ab(qualified=False);os_=self.c.status()['os'];self.assertEqual((os_['layout'],os_['reason'],os_['state']),('ab-1','boot_check_pending','unavailable'))
  self.assertEqual(os_['progress']['phase'],'available','the status document is still shown')
  with self.assertRaisesRegex(P.UpdateError,'update_layout_unqualified'):self.c.dispatch({'op':'os-install'})
  self.assertEqual(self.backend.calls,[])
 def test_qualified_install_queues_the_fixed_unit_and_blocks_every_other_job(self):
  self.backend.ab();os_=self.c.status()['os'];self.assertEqual((os_['state'],os_['has_update'],os_['can_install']),('available',True,True))
  self.assertEqual(os_['progress']['components'][1],{'name':'ui','from':None,'to':'1.4.0'})
  self.assertEqual(self.c.dispatch({'op':'os-install'})['job']['op'],'os-install');self.assertEqual(self.backend.calls,[('start','os-install')])
  self.assertEqual(self.c.status()['os']['state'],'installing')
  self.backend.record={'available':'0.4.0'}
  for op in ('install','check','os-check','os-install'):
   with self.assertRaisesRegex(P.UpdateError,'update_busy'):self.c.dispatch({'op':op})
  self.assertEqual(self.c.status()['ui']['state'],'busy')
  self.assertTrue(self.c.worker('os-install'));self.assertEqual(self.c.status()['os']['job']['outcome'],'staged')
 def test_os_updater_lock_or_ui_job_refuses_os_jobs(self):
  self.backend.ab();self.backend.os_busy=True
  for op in ('os-install','install','check'):
   with self.assertRaisesRegex(P.UpdateError,'update_busy'):self.c.dispatch({'op':op})
  self.assertEqual(self.c.status()['os']['state'],'busy');self.backend.os_busy=False
  self.c.dispatch({'op':'check'})
  with self.assertRaisesRegex(P.UpdateError,'update_busy'):self.c.dispatch({'op':'os-install'})
 def test_worker_rechecks_admission_as_root(self):
  self.backend.ab();self.c.dispatch({'op':'os-install'});self.backend.layout['qualified']=False
  self.assertFalse(self.c.worker('os-install'));self.backend.active=False;self.assertEqual(self.c.status()['os']['job']['outcome'],'refused')
 def test_known_bad_and_pending_trial_do_not_offer_install(self):
  self.backend.ab(known_bad=True);os_=self.c.status()['os'];self.assertEqual((os_['state'],os_['can_install'],os_['can_check']),('known-bad',False,True))
  self.backend.ab(phase='rebooting',result='staged',updated_at=BOOTED_AT+60);os_=self.c.status()['os']
  self.assertEqual((os_['state'],os_['can_install'],os_['progress']['stale']),('rebooting',False,False))
  with self.assertRaisesRegex(P.UpdateError,'update_not_available'):self.c.dispatch({'op':'os-install'})
 def test_stale_phases_are_reported_not_assumed(self):
  self.backend.ab(phase='downloading',file='root.img',bytes_done=5,bytes_total=10,updated_at=BOOTED_AT+60);os_=self.c.status()['os']
  self.assertEqual((os_['state'],os_['progress']['stale']),('stale',True),'no updater holds the lock: it will not finish')
  self.backend.os_busy=True;self.assertEqual(self.c.status()['os']['progress']['stale'],False)
  self.backend.os_busy=False;self.backend.ab(phase='rebooting',result='staged',updated_at=BOOTED_AT-60);os_=self.c.status()['os']
  self.assertEqual((os_['state'],os_['progress']['this_boot'],os_['progress']['stale']),('stale',False,True),'a restart came but boot-ok never reconciled it')
  self.backend.ab(phase='trial',updated_at=BOOTED_AT+10);self.assertEqual(self.c.status()['os']['state'],'stale','trial without boot-ok holding the lock')
 def test_results_are_bound_to_this_boot(self):
  self.backend.ab(phase='committed',result='committed',current='1.1.0',available='1.1.0',updated_at=BOOTED_AT+30)
  self.assertEqual(self.c.status()['os']['state'],'committed')
  self.backend.ab(phase='committed',result='committed',current='1.1.0',available='1.1.0',updated_at=BOOTED_AT-30)
  self.assertEqual(self.c.status()['os']['state'],'up-to-date','an older commit is history, not news')
  self.backend.ab(phase='rolled_back',result='trial-failed',known_bad=True,last_error='trial of 1.1.0 failed its health check; still on 1.0.0',updated_at=BOOTED_AT+30)
  os_=self.c.status()['os'];self.assertEqual((os_['state'],os_['can_install']),('rolled-back',False));self.assertIn('health check',os_['progress']['last_error'])
  self.backend.ab(phase='failed',result='interrupted',updated_at=BOOTED_AT+30);self.assertEqual(self.c.status()['os']['state'],'interrupted')
 def test_unreadable_status_is_unavailable_not_success(self):
  self.backend.ab();self.backend.os_doc=None;os_=self.c.status()['os']
  self.assertEqual((os_['state'],os_['can_check'],os_['can_install'],os_['progress']),('status-unavailable',False,False,None))
  with self.assertRaisesRegex(P.UpdateError,'update_status_unavailable'):self.c.dispatch({'op':'os-check'})
 def test_status_document_is_strictly_revalidated(self):
  good=doc('os',phase='downloading',bytes_done=1,bytes_total=2,notes={'title':'T','items':['<script>x</script>']})
  self.assertEqual(P.document(good,'os')['notes']['items'],['<script>x</script>'])
  for change in ({'phase':'exploded'},{'result':'yes'},{'schema':2},{'component':'ui'},{'bytes_done':3},{'known_bad':1},{'notes':{'title':'a‮b','items':[]}},{'notes':{'title':'x'*81,'items':[]}},
                 {'notes':{'title':'x','items':['y']*21}},{'notes':{'title':'x'}},{'last_error':'line\nbreak'},{'components':[{'name':'bootloader','from':None,'to':'1'}]},{'components':[{'name':'ui','from':None,'to':'1 2'}]},{'updated_at':True},{'extra':1}):
   with self.assertRaises(P.UpdateError,msg=change):P.document({**good,**change},'os')
  with self.assertRaises(P.UpdateError):P.document({k:v for k,v in good.items()if k!='file'},'os')

def write(path,data,mode=0o644):
 path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);path.chmod(mode);return path
def pin(path):data=path.read_bytes();return {'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
class RootFacts(Fixture):
 """Backend.os_layout(), lock probing and pinned execution against real files."""
 def setUp(self):
  super().setUp();b=self.base;self.boot='boot-1'
  self.ui=write(b/'sbin/lumenos-update',(ROOT/'services/lumenos-update/lumenos-update').read_bytes())
  self.osu=write(b/'sbin/lumenos-os-update',(ROOT/'services/lumenos-ab/lumenos-os-update').read_bytes())
  self.abctl=write(b/'sbin/lumenos-abctl',(ROOT/'services/lumenos-ab/lumenos-abctl').read_bytes())
  self.meta=write(b/'lib/updates-backend.json',json.dumps({'schema':1,**pin(self.ui),'os':{'updater':pin(self.osu),'abctl':pin(self.abctl)}}).encode())
  write(b/'share/layout',b'ab-1\n');write(b/'cmdline',b'console=ttymxc1 lumenos.slot=a lumenos.datauuid=0f\n');(b/'userdata').mkdir()
  self.receipt({'active':'a','trial':None,'tries_left':0,'seq':3});self.mounted=True
  self.backend=P.Backend(updater=self.ui,os_updater=self.osu,abctl=self.abctl,metadata=self.meta,owner=os.getuid(),layout=b/'share/layout',receipt=b/'run/layout.json',
   userdata=b/'userdata',cmdline=b/'cmdline',ui_lock=b/'var/lock',conf=b/'etc/update.conf',os_defaults=b/'share/os-update.conf',boot=lambda:self.boot,mounted=lambda p:self.mounted)
 def receipt(self,control,**fields):
  write(self.base/'run/layout.json',json.dumps({'schema':1,'layout':'ab-1','boot_id':'boot-1','booted':'a','control':control,'written_at':1,**fields}).encode())
 def facts(self):f=self.backend.os_layout();return f['layout'],f['qualified'],f['reason']
 def test_qualified_only_with_every_root_fact(self):
  self.assertEqual(self.facts(),('ab-1',True,None));self.assertEqual(self.backend.os_layout()['control'],{'active':'a','trial':None,'seq':3})
 def test_single_root_and_unknown_markers(self):
  (self.base/'share/layout').unlink();self.assertEqual(self.facts(),('single-root',False,'single_root'))
  write(self.base/'share/layout',b'ab-2\n');self.assertEqual(self.facts(),('unknown',False,'layout_unknown'))
 def test_receipt_must_be_this_boots_and_untried(self):
  self.boot='boot-2';self.assertEqual(self.facts(),('ab-1',False,'boot_check_pending'))
  self.boot='boot-1';(self.base/'run/layout.json').unlink();self.assertEqual(self.facts(),('ab-1',False,'boot_check_pending'))
  self.receipt({'active':'a','trial':'b','tries_left':2,'seq':3});self.assertEqual(self.facts(),('ab-1',False,'layout_unverified'))
  self.receipt({'active':'b','trial':None,'tries_left':0,'seq':3},booted='b');self.assertEqual(self.facts(),('ab-1',False,'layout_unverified'),'kernel says a')
  self.receipt({'active':'a','trial':None,'tries_left':0,'seq':3},extra=1);self.assertEqual(self.facts(),('ab-1',False,'layout_unverified'))
  (self.base/'run/layout.json').chmod(0o666);self.assertEqual(self.facts()[1],False,'a writable receipt is not trusted')
 def test_kernel_slot_mount_and_pins_are_required(self):
  write(self.base/'cmdline',b'console=ttymxc1\n');self.assertEqual(self.facts(),('ab-1',False,'layout_unverified'))
  write(self.base/'cmdline',b'lumenos.slot=a lumenos.slot=b\n');self.assertEqual(self.facts(),('ab-1',False,'layout_unverified'))
  write(self.base/'cmdline',b'lumenos.slot=a\n');self.mounted=False;self.assertEqual(self.facts(),('ab-1',False,'layout_unverified'))
  self.mounted=True;self.osu.write_bytes(self.osu.read_bytes()+b'#\n');self.assertEqual(self.facts(),('ab-1',False,'updater_mismatch'))
  self.osu.unlink();self.assertEqual(self.facts(),('ab-1',False,'updater_missing'))
  write(self.osu,(ROOT/'services/lumenos-ab/lumenos-os-update').read_bytes());write(self.meta,json.dumps({'schema':1,**pin(self.ui)}).encode());self.assertEqual(self.facts(),('ab-1',False,'updater_mismatch'),'an older pin without os')
 def test_lock_is_read_from_proc_locks_never_taken(self):
  lock=write(self.base/'var/lock',b'');self.assertFalse(self.backend.lock_held(lock));self.assertFalse(self.backend.lock_held(self.base/'missing'))
  child=subprocess.Popen(['/usr/bin/python3','-c','import fcntl,sys,time;f=open(sys.argv[1]);fcntl.flock(f,fcntl.LOCK_EX);print(1,flush=True);time.sleep(30)',str(lock)],stdout=subprocess.PIPE)
  try:
   child.stdout.readline();self.assertTrue(self.backend.lock_held(lock))
   with open(lock)as f:
    with self.assertRaises(BlockingIOError):fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
  finally:child.kill();child.wait()
  self.assertFalse(self.backend.lock_held(lock))
  self.backend.locks=self.base/'no-proc-locks';self.assertTrue(self.backend.lock_held(lock),'unknown is busy')
 def test_os_cli_runs_held_pinned_inodes_with_held_libraries(self):
  seen={}
  def run(args,**kw):
   seen['args']=args;seen['env']=kw['env'];seen['fds']=kw['pass_fds']
   seen['bytes']=[Path('/proc/self/fd/'+str(f)).read_bytes()for f in kw['pass_fds']]
   return subprocess.CompletedProcess(args,0,b'{"x":1}',b'')
  with mock.patch.object(P.subprocess,'run',side_effect=run):self.assertEqual(self.backend.os_cli('status-json'),(0,{'x':1}))
  self.assertEqual(seen['args'][:2],['/usr/bin/python3','-I']);self.assertEqual(seen['args'][3:],['status','--json'])
  self.assertEqual(seen['bytes'],[self.osu.read_bytes(),self.ui.read_bytes(),self.abctl.read_bytes()])
  self.assertEqual(seen['env']['LUMENOS_UPDATE_LIB'],'/proc/self/fd/'+str(seen['fds'][1]));self.assertEqual(seen['env']['LUMENOS_ABCTL_LIB'],'/proc/self/fd/'+str(seen['fds'][2]))
  self.assertEqual(set(seen['env']),{'PATH','LANG','LUMENOS_UPDATE_LIB','LUMENOS_ABCTL_LIB'},'no device, userdata or channel override reaches the updater')
  for f in seen['fds']:
   with self.assertRaises(OSError):os.fstat(f)
  with mock.patch.object(P.subprocess,'run',side_effect=run):self.backend.os_cli('install')
  self.assertEqual(seen['args'][3:],['apply','--now'])
  self.abctl.write_bytes(b'# swapped\n')
  with mock.patch.object(P.subprocess,'run')as command:
   with self.assertRaisesRegex(P.UpdateError,'update_backend_mismatch'):self.backend.os_cli('status-json')
   command.assert_not_called()
 @unittest.skipUnless(Path('/usr/bin/python3').exists(),'needs /usr/bin/python3')
 def test_real_status_json_commands_answer_through_held_fds(self):
  # Real updaters, real subprocess: they read only their (absent here) status files.
  ui=P.document(self.backend.cli('status-json')[1],'ui');self.assertEqual((ui['schema'],ui['component']),(1,'ui'))
  os_=self.backend.os_document();self.assertEqual((os_['component'],os_['phase']),('os','idle') if not Path('/lumenos/userdata/os-update/status.json').exists() else ('os',os_['phase']))
 def test_os_channel_comes_from_image_default_then_owner_config(self):
  write(self.base/'share/os-update.conf',b'OS_CHANNEL_URL=https://example.test/image-stable.json?x=1\n');write(self.base/'etc/update.conf',b'UI_CHANNEL_URL=https://example.test/ui.json\n')
  self.assertEqual(self.backend.os_config(),'https://example.test/image-stable.json')
  write(self.base/'etc/update.conf',b'OS_CHANNEL_URL=https://user:pw@example.test/x.json\n')
  with self.assertRaisesRegex(P.UpdateError,'update_channel_invalid'):self.backend.os_config()
 def test_boot_time_from_proc_stat(self):
  write(self.base/'stat',b'cpu 1 2\nbtime 1999990000\n');self.backend.proc_stat=self.base/'stat';self.assertEqual(self.backend.booted_at(),1999990000)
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
  for op in ('status','check','install','os-check','os-install'):self.assertEqual(H.decode(json.dumps({'op':op}).encode()+b'\n'),{'op':op})
  for value in (b'{"op":"check","op":"install"}\n',b'{"op":"check","url":"x"}\n',b'{}\n',b'x'*1025,b'{"op":"os-install","unit":"x"}\n',b'{"op":"reboot"}\n'):
   with self.assertRaises(H.P.UpdateError):H.decode(value)
 def test_units_are_fixed_and_os_units_need_the_ab_marker(self):
  for op,unit in P.UNITS.items():
   text=(BASE/unit).read_text();self.assertIn('ExecStart=/usr/bin/python3 -I /usr/local/lib/lumenos-control/update-worker.py '+op+'\n',text)
   if op in P.OS_OPS:self.assertIn('ConditionPathExists=/usr/share/lumenos/layout\n',text)
  self.assertIn('PrivateDevices=yes',(BASE/'lumenos-control-os-check.service').read_text())
  self.assertIn('ExecStart=/usr/bin/python3 -I /usr/local/lib/lumenos-control/update-helper.py\n',(BASE/'lumenos-control-updates@.service').read_text())
if __name__=='__main__':unittest.main()
