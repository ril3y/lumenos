"""Fixed UI and OS update jobs and passive status. Fakes only: no host update/systemd/network/device."""
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from unittest import mock
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
P=load('updates_policy_test',BASE/'updates_policy.py')
BOOTED_AT=1999990000
BOOT='11111111-2222-3333-4444-555555555555';OLD_BOOT='99999999-2222-3333-4444-555555555555'
def doc(component,**fields):
 # Written this boot by a timer (no op_id), long before any test job (monotonic 1 s).
 d={k:None for k in P.FIELDS};d.update(schema=1,component=component,phase='idle',known_bad=False,components=[],boot_id=BOOT,monotonic_ms=1000);d.update(fields);return d
class Backend:
 """Controller fake: every root fact is a plain attribute."""
 def __init__(self):
  self.calls=[];self.active=False;self.busy=False;self.os_busy=False;self.mutation_busy=False;self.result='installed';self.available='0.4.0';self.installed='0.4.0-dev.1';self.record={}
  self.layout={'layout':'single-root','admitted':False,'hardware_qualified':False,'reason':'single_root','slot':None,'control':None};self.os_doc=None;self.ui_doc=doc('ui');self.os_result='staged'
 def settings(self,op='settings',value=None):
  self.calls.append((op,value));return {'schema':1,'automatic':{},'developer':{},'fingerprints':{},'installed_origin':{}}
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
 def activity(self):return {'available':True,'os_available':True,'active':self.active,'updater_busy':self.busy,'os_busy':self.os_busy,'mutation_busy':self.mutation_busy}
 def start(self,op):self.calls.append(('start',op));self.active=True
 def run(self,op,op_id=None):
  self.calls.append(('run',op));self.op_id=op_id
  if op=='os-install':
   if not self.layout['admitted']:raise P.UpdateError('update_layout_not_admitted')
   return self.os_result
  if op=='check':self.record.update(available=self.available,last_check=2000000000);return 'checked'
  if self.result=='installed':self.installed=self.available
  return self.result
 def ab(self,admitted=True,**fields):
  self.layout={'layout':'ab-1','admitted':admitted,'hardware_qualified':False,'reason':None if admitted else 'boot_check_pending','slot':'a','control':{'active':'a','trial':None,'seq':4}if admitted else None}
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
  self.tick=[1000.]
  self.c=P.Controller(backend=self.backend,state=self.base/'state',owner=os.getuid(),boot=lambda:BOOT,now=lambda:2000000000.,monotonic=lambda:self.tick[0])
class Updates(Jobs):
 def test_delta_progress_keeps_network_and_local_counters_separate_and_old_docs_valid(self):
  old=doc('os',phase='downloading',bytes_done=5,bytes_total=10)
  self.assertEqual(P.document(old,'os')['bytes_done'],5)
  new={**old,'downloaded_bytes':5,'reused_bytes':1000000,'transfer_phase':'reusing','fallback_reason':None}
  out=P.document(new,'os')
  self.assertEqual((out['bytes_done'],out['bytes_total'],out['downloaded_bytes'],out['reused_bytes']),(5,10,5,1000000))
  full={**new,'bytes_done':15,'bytes_total':20,'downloaded_bytes':15,'reused_bytes':0,
        'transfer_phase':'fallback','fallback_reason':'optional download is missing'}
  out=P.document(full,'os');self.assertLessEqual(out['bytes_done'],out['bytes_total'])
  self.assertEqual(out['transfer_phase'],'fallback')
  for change in ({'reused_bytes':True},{'downloaded_bytes':-1},{'transfer_phase':'pretend'}):
   with self.assertRaises(P.UpdateError):P.document({**new,**change},'os')

 def test_settings_do_not_start_jobs_and_queued_or_busy_updates_refuse_mutation(self):
  self.assertEqual(self.c.dispatch({'op':'settings'})['schema'],1)
  value={'op':'settings-automatic','expected_revision':0,'components':{'ui':{},'os':{}}}
  self.assertEqual(self.c.dispatch(value)['schema'],1)
  self.assertNotIn(('start','settings-automatic'),self.backend.calls)
  self.backend.mutation_busy=True
  with self.assertRaisesRegex(P.UpdateError,'update_busy'):self.c.dispatch(value)
  self.backend.mutation_busy=False;self.c.dispatch({'op':'check'})
  with self.assertRaisesRegex(P.UpdateError,'update_busy'):self.c.dispatch(value)
  for bad in (value|{'url':'x'},value|{'expected_revision':True},value|{'components':{'ui':{}}}):
   with self.assertRaises(P.UpdateError):self.c.dispatch(bad)
 def test_status_is_passive_and_older_channel_is_not_an_update(self):
  self.backend.record={'available':'0.1.0','last_check':1999999000}
  state=self.c.status();self.assertFalse(state['ui']['has_update']);self.assertEqual(state['ui']['state'],'up-to-date');self.assertEqual(state['apps'],[]);self.assertFalse(state['os']['admitted']);self.assertFalse(state['os']['hardware_qualified']);self.assertEqual(self.backend.calls,[])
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
  self.c.dispatch({'op':'check'});self.backend.active=False;self.c.boot=lambda:OLD_BOOT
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
  self.c.dispatch({'op':'check'});self.backend.active=False
  self.c.now=lambda:1.;self.tick[0]+=16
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
   with self.assertRaisesRegex(P.UpdateError,'update_layout_not_admitted'):self.c.dispatch({'op':op})
  self.assertEqual(self.backend.calls,[])
 def test_unconfirmed_ab_layout_is_refused_until_boot_ok_receipt(self):
  self.backend.ab(admitted=False);os_=self.c.status()['os'];self.assertEqual((os_['layout'],os_['reason'],os_['state']),('ab-1','boot_check_pending','unavailable'))
  self.assertEqual(os_['progress']['phase'],'available','the status document is still shown')
  with self.assertRaisesRegex(P.UpdateError,'update_layout_not_admitted'):self.c.dispatch({'op':'os-install'})
  self.assertEqual(self.backend.calls,[])
 def test_admitted_install_queues_the_fixed_unit_and_blocks_every_other_job(self):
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
  self.backend.ab();self.c.dispatch({'op':'os-install'});self.backend.layout['admitted']=False
  self.assertFalse(self.c.worker('os-install'));self.backend.active=False;self.assertEqual(self.c.status()['os']['job']['outcome'],'refused')
 def test_known_bad_and_pending_trial_do_not_offer_install(self):
  self.backend.ab(known_bad=True);os_=self.c.status()['os'];self.assertEqual((os_['state'],os_['can_install'],os_['can_check']),('known-bad',False,True))
  self.backend.ab(phase='rebooting',result='staged',updated_at=BOOTED_AT+60);os_=self.c.status()['os']
  self.assertEqual((os_['state'],os_['can_install'],os_['progress']['stale']),('rebooting',False,False))
  with self.assertRaisesRegex(P.UpdateError,'update_not_available'):self.c.dispatch({'op':'os-install'})
 def test_a_refused_restart_asks_the_owner_to_restart_and_offers_no_install(self):
  for phase in ('staged','trial'):
   self.backend.ab(phase=phase,result='reboot-refused',last_error='restart was refused',updated_at=BOOTED_AT+60);os_=self.c.status()['os']
   self.assertEqual((os_['state'],os_['can_install'],os_['progress']['stale']),('restart-needed',False,False),phase)
  self.backend.ab(phase='staged',result='reboot-refused',updated_at=BOOTED_AT-60,boot_id=OLD_BOOT)
  self.assertNotEqual(self.c.status()['os']['state'],'restart-needed','an earlier boot\'s refusal is not this boot\'s')
  self.backend.os_result='reboot-refused';self.backend.ab();self.c.dispatch({'op':'os-install'})
  self.assertTrue(self.c.worker('os-install'));self.assertEqual(self.c.status()['os']['job']['outcome'],'reboot-refused')
 def test_a_refused_restart_on_an_unadmitted_trial_boot_still_asks_for_a_restart(self):
  self.backend.ab(phase='trial',result='reboot-refused',last_error='restart was refused',updated_at=BOOTED_AT+60)
  self.backend.layout.update(admitted=False,reason='boot_check_pending')
  os_=self.c.status()['os']
  self.assertEqual((os_['state'],os_['admitted'],os_['can_install'],os_['can_check']),('restart-needed',False,False,False))
  self.assertEqual(os_['progress']['result'],'reboot-refused')
  self.backend.ab(phase='trial',result='unhealthy',updated_at=BOOTED_AT+60);self.backend.layout.update(admitted=False,reason='boot_check_pending')
  self.assertEqual(self.c.status()['os']['state'],'unavailable','only a refusal overrides the unadmitted answer')
 def test_boot_policy_failure_is_visible_while_unadmitted_without_offering_updates(self):
  for phase,result in (('rebooting','unhealthy'),('failed','error'),('failed','unhealthy')):
   self.backend.ab(admitted=False,phase=phase,result=result,last_error='scheduled update safeguards failed verification',updated_at=BOOTED_AT+60)
   os_=self.c.status()['os']
   self.assertEqual((os_['state'],os_['admitted'],os_['can_check'],os_['can_install']),('failed',False,False,False))
   self.assertIn('scheduled update safeguards',os_['progress']['last_error'])
  self.backend.ab(admitted=True,phase='failed',result='unhealthy',last_error='scheduled update safeguards failed verification',policy_fault={'boot_id':BOOT,'reason':'update_policy_failed','detail':'verification refused'},updated_at=BOOTED_AT+60)
  os_=self.c.status()['os']
  self.assertEqual((os_['admitted'],os_['state'],os_['can_check'],os_['can_install']),
                   (False,'failed',False,False),'health refusal withdraws even an older receipt from this boot')
  self.assertEqual(os_['reason'],'update_policy_failed')
  self.backend.layout.update(admitted=False,reason='boot_check_pending')
  self.backend.os_doc['policy_fault']['boot_id']=OLD_BOOT
  self.backend.os_doc['boot_id']=OLD_BOOT
  self.assertEqual(self.c.status()['os']['state'],'unavailable','a prior boot failure is not this boot judgment')
 def test_stale_phases_are_reported_not_assumed(self):
  self.backend.ab(phase='downloading',file='root.img',bytes_done=5,bytes_total=10,updated_at=BOOTED_AT+60);os_=self.c.status()['os']
  self.assertEqual((os_['state'],os_['progress']['stale']),('stale',True),'no updater holds the lock: it will not finish')
  self.backend.os_busy=True;self.assertEqual(self.c.status()['os']['progress']['stale'],False)
  self.backend.os_busy=False;self.backend.ab(phase='rebooting',result='staged',updated_at=BOOTED_AT-60,boot_id=OLD_BOOT);os_=self.c.status()['os']
  self.assertEqual((os_['state'],os_['progress']['this_boot'],os_['progress']['stale']),('stale',False,True),'a restart came but boot-ok never reconciled it')
  self.backend.ab(phase='trial',updated_at=BOOTED_AT+10);self.assertEqual(self.c.status()['os']['state'],'stale','trial without boot-ok holding the lock')
 def test_results_are_bound_to_this_boot(self):
  self.backend.ab(phase='committed',result='committed',current='1.1.0',available='1.1.0',updated_at=BOOTED_AT+30)
  self.assertEqual(self.c.status()['os']['state'],'committed')
  self.backend.ab(phase='committed',result='committed',current='1.1.0',available='1.1.0',updated_at=BOOTED_AT-30,boot_id=OLD_BOOT)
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

 def test_policy_fault_is_strict_optional_boot_bound_and_preserves_rollback(self):
  legacy=doc('os');self.assertNotIn('policy_fault',P.document(legacy,'os'))
  fault={'boot_id':BOOT,'reason':'update_policy_failed','detail':'verification refused'}
  for invalid in ([],{},dict(fault,extra=1),dict(fault,boot_id='x'),dict(fault,reason='other'),dict(fault,detail='x'*201)):
   with self.assertRaises(P.UpdateError):P.document(doc('os',policy_fault=invalid),'os')
  self.backend.ab(phase='rolled_back',result='trial-failed',last_error='trial failed; still on 1.0.0',policy_fault=fault)
  value=self.c.status()['os']
  self.assertEqual((value['state'],value['reason'],value['admitted']),('rolled-back','update_policy_failed',False))
  self.assertEqual(value['progress']['last_error'],'trial failed; still on 1.0.0')
  self.assertEqual(value['progress']['policy_fault'],{'reason':'update_policy_failed','detail':'verification refused'},
                   'a current-boot fault is shown with its exact reason and detail, without writer identity')
  prior_detail='safeguard fault recorded only during the earlier boot'
  self.backend.os_doc['policy_fault']=dict(fault,boot_id=OLD_BOOT,detail=prior_detail)
  previous=self.c.status()['os']
  self.assertTrue(previous['admitted'])
  self.assertIsNone(previous['progress']['policy_fault'],'earlier-boot detail is withheld even when the operation document itself is current')
  self.assertNotIn(prior_detail,json.dumps(previous),'the prior-boot detail must not leak elsewhere in the owner response')

class JobBinding(Jobs):
 """A status document is the latest job's own, provably later, or withheld: never an earlier result."""
 def committed(self,**fields):
  self.backend.ab(**{'phase':'committed','result':'committed','current':'1.0.0','available':'1.1.0','updated_at':1999990030,**fields})
 def test_previous_commit_is_not_the_new_install_result(self):
  # Review repro: a committed document from earlier this boot, then a new install at 2000000000.
  self.committed();self.assertEqual(self.c.status()['os']['state'],'committed')
  self.tick[0]=5000.;job=self.c.dispatch({'op':'os-install'})['job'];os_=self.c.status()['os']
  self.assertEqual((os_['state'],os_['progress'],os_['progress_withheld']),('installing',None,True),'no banner from the earlier run')
  # The job's updater writes its first document: it is shown, as the job's own.
  self.backend.os_doc=doc('os',phase='downloading',current='1.0.0',available='1.1.0',bytes_done=1,bytes_total=9,op_id=job['id'],monotonic_ms=5001000)
  os_=self.c.status()['os'];self.assertEqual((os_['state'],os_['progress']['phase'],os_['progress']['operation'],os_['progress_withheld']),('installing','downloading','job',False))
  self.assertFalse({'op_id','boot_id','monotonic_ms'}&set(os_['progress']),'writer stamps stay root-side')
 def test_failed_status_write_never_shows_the_earlier_result(self):
  # The updater ran (job done) but its status write failed: the old commit stays on disk.
  self.committed();self.tick[0]=5000.;self.c.dispatch({'op':'os-install'});self.assertTrue(self.c.worker('os-install'));self.backend.active=False
  for _ in range(3): # persistent: every later read still withholds it
   os_=self.c.status()['os'];self.assertEqual((os_['state'],os_['progress'],os_['progress_withheld']),('result-unconfirmed',None,True))
  self.assertTrue(os_['can_check'],'a check is the way forward')
  self.backend.ui_doc=doc('ui',phase='committed',result='installed',current='0.4.0',updated_at=1999990030);self.backend.record={'available':'0.4.0'}
  self.c.dispatch({'op':'install'});self.c.worker('install');self.backend.active=False;ui=self.c.status()['ui']
  self.assertEqual((ui['progress'],ui['progress_withheld'],ui['job']['outcome']),(None,True,'installed'))
 def test_later_timer_and_boot_ok_documents_are_shown_as_other_runs(self):
  self.backend.ab();self.tick[0]=5000.;self.c.dispatch({'op':'os-check'});self.c.worker('os-check');self.backend.active=False
  self.backend.ab(phase='up_to_date',result='checked',monotonic_ms=6000000);p=self.c.status()['os']['progress']
  self.assertEqual((p['operation'],p['this_boot']),('other',True),'a timer run after the job (same boot, later monotonic)')
  self.backend.ab(phase='up_to_date',result='checked',monotonic_ms=4999999);self.assertIsNone(self.c.status()['os']['progress'],'a millisecond before the job is older')
  self.backend.ab(phase='up_to_date',result='checked',boot_id=None,monotonic_ms=None);self.assertIsNone(self.c.status()['os']['progress'],'no boot id: not orderable')
 def test_reboot_into_trial_and_commit_after_the_install_job(self):
  self.backend.ab();self.tick[0]=5000.;job=self.c.dispatch({'op':'os-install'})['job'];self.backend.os_doc=doc('os',phase='rebooting',result='staged',current='1.0.0',available='1.1.0',op_id=job['id'],monotonic_ms=5100000)
  self.assertEqual(self.c.status()['os']['progress']['operation'],'job')
  # New boot: boot-ok commits (no op_id, small monotonic) and the old job never finished.
  NEW='22222222-2222-3333-4444-555555555555';self.c.boot=lambda:NEW;self.tick[0]=30.;self.backend.active=False
  self.backend.ab(phase='committed',result='committed',current='1.1.0',available='1.1.0',boot_id=NEW,monotonic_ms=20000);os_=self.c.status()['os']
  self.assertEqual((os_['state'],os_['progress']['operation'],os_['progress']['this_boot']),('committed','other',True))
 def test_this_boot_is_the_kernel_boot_id_not_wall_time(self):
  # Clock steps: wall stamps before btime (clock stepped back) or far in the future (RTC not set).
  self.committed(updated_at=1000);self.assertEqual(self.c.status()['os']['state'],'committed','same boot id, clock stepped back')
  self.committed(updated_at=2**40,boot_id=OLD_BOOT);os_=self.c.status()['os'];self.assertEqual((os_['state'],os_['progress']['this_boot']),('available',False),'future wall time, earlier boot: not committed news')
  self.c.now=lambda:5.;self.tick[0]=5000.;self.c.dispatch({'op':'os-check'})
  self.backend.os_doc=doc('os',phase='checking',updated_at=1,monotonic_ms=5000500);self.assertEqual(self.c.status()['os']['progress']['phase'],'checking','ordered by monotonic, not by updated_at')
 def test_busy_refusal_from_the_shared_lock_is_reported(self):
  self.backend.ab();self.backend.mutation_busy=True
  for op in ('check','install','os-check','os-install'):
   with self.assertRaisesRegex(P.UpdateError,'update_busy'):self.c.dispatch({'op':op})
  self.assertEqual((self.c.status()['ui']['state'],self.c.status()['os']['state']),('busy','busy'))
  self.backend.mutation_busy=False;self.c.dispatch({'op':'os-check'})
  def taken(op,op_id=None):raise P.UpdateError('update_busy') # a timer took the lock after dispatch
  self.backend.run=taken;self.assertFalse(self.c.worker('os-check'));self.backend.active=False;os_=self.c.status()['os']
  self.assertEqual((os_['job']['outcome'],os_['state'],os_['progress']),('busy-refused','busy-refused',None))
 def test_worker_hands_its_job_id_to_the_updater(self):
  job=self.c.dispatch({'op':'check'})['job'];self.c.worker('check');self.assertEqual(self.backend.op_id,job['id'])
 def test_writer_stamps_are_validated(self):
  good=doc('os',op_id='a'*32)
  for change in ({'op_id':'A'*32},{'op_id':'x'},{'op_id':1},{'boot_id':'../x'},{'boot_id':'1'*37},{'monotonic_ms':-1},{'monotonic_ms':1.5},{'monotonic_ms':True}):
   with self.assertRaises(P.UpdateError,msg=change):P.document({**good,**change},'os')
  with self.assertRaises(P.UpdateError):P.document({k:v for k,v in good.items()if k!='op_id'},'os')

UPDATER=ROOT/'services/lumenos-update/lumenos-update';OS_UPDATER=ROOT/'services/lumenos-ab/lumenos-os-update';ABCTL=ROOT/'services/lumenos-ab/lumenos-abctl'
# A held lock in a real process: load the real updater module, enter its lock, report, wait for stdin to close.
HOLD="""import importlib.machinery,importlib.util,sys
def load(name,path):
 l=importlib.machinery.SourceFileLoader(name,path);m=importlib.util.module_from_spec(importlib.util.spec_from_loader(name,l));l.exec_module(m);return m
m=load('u',sys.argv[1])
kind=sys.argv[2]
ctx={'ui':lambda:m.exclusive(),'os':lambda:m.exclusive(),'os-wait':lambda:m.exclusive(wait=20)}[kind]()
with ctx:
 print('held',flush=True);sys.stdin.read()
print('released',flush=True)
"""
KILLED="""import importlib.machinery,importlib.util,sys,time
l=importlib.machinery.SourceFileLoader('u',sys.argv[1]);m=importlib.util.module_from_spec(importlib.util.spec_from_loader('u',l));l.exec_module(m)
st=m.open_status('ui');st.set(phase='checking',result=None);st.set(phase='downloading',file='ui.tar.gz',bytes_done=1,bytes_total=9)
print('writing',flush=True);time.sleep(60)
"""
@unittest.skipUnless(Path('/usr/bin/python3').exists(),'needs /usr/bin/python3')
class RealProcesses(Fixture):
 """Real updater processes and real flock()s: the shared mutation lock and job-stamped status writes."""
 def setUp(self):
  super().setUp();b=self.base;(b/'userdata').mkdir();write(b/'layout',b'ab-1\n');write(b/'cmdline',b'lumenos.slot=a\n');write(b/'boot_id',(BOOT+'\n').encode())
  self.env={'PATH':'/usr/bin:/bin','LANG':'C','LUMENOS_UPDATE_LIB':str(UPDATER),'LUMENOS_ABCTL_LIB':str(ABCTL),'LUMENOS_USERDATA':str(b/'userdata'),'LUMENOS_LAYOUT_FILE':str(b/'layout'),
   'LUMENOS_CMDLINE':str(b/'cmdline'),'LUMENOS_AB_DEVICE':str(b/'control'),'LUMENOS_UPDATE_CONF':str(b/'update.conf'),'LUMENOS_UPDATE_STATE':str(b/'ui-state'),'LUMENOS_UPDATE_OPT':str(b/'opt'),
   'LUMENOS_OS_UPDATE_DEFAULTS':str(b/'defaults.conf'),'LUMENOS_OS_LAYOUT_RECEIPT':str(b/'run/layout.json'),'LUMENOS_BOOT_ID_FILE':str(b/'boot_id'),
   'LUMENOS_UPDATE_MUTATION_LOCK':str(b/'run-update/mutation.lock'),'LUMENOS_UPDATE_PLATFORM':str(b/'platform.json')}
 def hold(self,script,kind):
  child=subprocess.Popen(['/usr/bin/python3','-I','-c',HOLD,str(script),kind],env=self.env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
  self.addCleanup(lambda:(child.kill(),child.wait()))
  return child
 def cli(self,script,*argv,**env):
  return subprocess.run(['/usr/bin/python3','-I',str(script),*argv],env={**self.env,**env},stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=60)
 def test_ui_and_os_updaters_never_mutate_at_once(self):
  for holder,other,argv,status in ((UPDATER,OS_UPDATER,('check',),self.base/'userdata/os-update/status.json'),(OS_UPDATER,UPDATER,('check','--component','ui'),self.base/'ui-state/status-ui.json'),
                                   (UPDATER,OS_UPDATER,('apply','--now','--no-reboot'),self.base/'userdata/os-update/status.json'),(OS_UPDATER,UPDATER,('apply','--now'),self.base/'ui-state/status-ui.json'),(UPDATER,UPDATER,('rollback',),None)):
   with self.subTest(holder=holder.name,other=other.name,argv=argv):
    child=self.hold(holder,'ui'if holder==UPDATER else 'os');self.assertEqual(child.stdout.readline(),'held\n')
    r=self.cli(other,*argv);self.assertEqual(r.returncode,75,r.stderr+r.stdout);self.assertIn('another',r.stdout+r.stderr)
    if status is not None:self.assertFalse(status.exists(),'refused before any status write')
    child.stdin.close();self.assertEqual(child.stdout.readline(),'released\n');child.wait(10)
 def test_control_sees_the_shared_lock_held_by_a_real_process(self):
  backend=P.Backend(owner=os.getuid(),ui_lock=self.base/'ui-state/lock',userdata=self.base/'userdata',mutation_lock=self.base/'run-update/mutation.lock')
  child=self.hold(OS_UPDATER,'os');child.stdout.readline()
  self.assertTrue(backend.lock_held(backend.mutation_lock));self.assertTrue(backend.lock_held(backend.os_lock));self.assertFalse(backend.lock_held(backend.ui_lock))
  child.stdin.close();child.wait(10);self.assertFalse(backend.lock_held(backend.mutation_lock))
 def test_boot_ok_waits_for_the_lock_instead_of_failing(self):
  holder=self.hold(UPDATER,'ui');holder.stdout.readline()
  waiter=self.hold(OS_UPDATER,'os-wait');time.sleep(1.5);self.assertIsNone(waiter.poll(),'still waiting, not refused')
  holder.stdin.close();self.assertEqual(waiter.stdout.readline(),'held\n');waiter.stdin.close();self.assertEqual(waiter.stdout.readline(),'released\n')
 def test_busy_exit_maps_to_a_busy_refusal_not_a_failure(self):
  updater=write(self.base/'sbin/lumenos-update',b'import sys\nsys.exit(75)\n');meta=write(self.base/'lib/updates-backend.json',json.dumps({'schema':1,**pin(updater)}).encode())
  backend=P.Backend(updater=updater,metadata=meta,owner=os.getuid())
  with self.assertRaisesRegex(P.UpdateError,'update_busy'):backend.run('check','b'*32)
 def test_status_writes_carry_the_job_boot_and_monotonic_stamps(self):
  r=self.cli(UPDATER,'status','--json');doc_=json.loads(r.stdout);self.assertEqual((doc_['op_id'],doc_['boot_id']),(None,None),'nothing written yet')
  child=subprocess.Popen(['/usr/bin/python3','-I','-c',KILLED,str(UPDATER)],env={**self.env,'LUMENOS_UPDATE_OP_ID':'c'*32},stdout=subprocess.PIPE,text=True)
  self.addCleanup(lambda:(child.kill(),child.wait()))
  self.assertEqual(child.stdout.readline(),'writing\n');now=time.clock_gettime(time.CLOCK_MONOTONIC)*1000
  written=P.document(json.loads(self.cli(UPDATER,'status','--json').stdout),'ui')
  self.assertEqual((written['op_id'],written['boot_id'],written['phase']),('c'*32,BOOT,'downloading'));self.assertLessEqual(written['monotonic_ms'],now)
  bad=json.loads(self.cli(UPDATER,'status','--json',LUMENOS_UPDATE_OP_ID='../x').stdout);self.assertEqual(bad['op_id'],'c'*32,'status --json only reads')
 def test_sigkill_mid_run_then_replay_and_a_new_job(self):
  # The job's updater is SIGKILLed mid-download: its document stays, stamped with its job id.
  backend=Backend();c=P.Controller(backend=backend,state=self.base/'state',owner=os.getuid(),boot=lambda:BOOT,now=lambda:2000000000.)
  backend.record={'available':'0.4.0'};job=c.dispatch({'op':'install'})['job'];self.assertTrue(c.store.read()['phase']=='queued')
  with c.store.lock():current=c.store.read();current['phase']='running';c.store.write(current) # the worker started it
  child=subprocess.Popen(['/usr/bin/python3','-I','-c',KILLED,str(UPDATER)],env={**self.env,'LUMENOS_UPDATE_OP_ID':job['id']},stdout=subprocess.PIPE,text=True)
  self.assertEqual(child.stdout.readline(),'writing\n');child.send_signal(signal.SIGKILL);child.wait(10)
  real=json.loads(self.cli(UPDATER,'status','--json').stdout);backend.ui_doc=real
  backend.active=False;c.monotonic=lambda:time.monotonic()+16;ui=c.status()['ui']
  self.assertEqual((ui['state'],ui['progress']['operation'],ui['progress']['stale']),('interrupted','job',True),'the killed run is shown as the job\'s, and stale')
  # Replay: the same job cannot be run again by a restarted worker.
  with self.assertRaisesRegex(P.UpdateError,'update_job_invalid'):c.worker('install')
  # A new job: the killed run's document is withheld until the new run writes its own.
  c.dispatch({'op':'check'});ui=c.status()['ui']
  self.assertEqual((ui['state'],ui['progress'],ui['progress_withheld']),('checking',None,True))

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
  self.delta=write(b/'lib/os_delta.py',(ROOT/'services/lumenos-update/os_delta.py').read_bytes())
  self.meta=write(b/'lib/updates-backend.json',json.dumps({'schema':1,**pin(self.ui),'os':{'updater':pin(self.osu),'abctl':pin(self.abctl),'delta':pin(self.delta)}}).encode())
  write(b/'share/layout',b'ab-1\n');write(b/'cmdline',b'console=ttymxc1 lumenos.slot=a lumenos.datauuid=0f\n');(b/'userdata').mkdir()
  self.receipt({'active':'a','trial':None,'tries_left':0,'seq':3});self.mounted=True
  self.backend=P.Backend(updater=self.ui,os_updater=self.osu,abctl=self.abctl,os_delta=self.delta,metadata=self.meta,owner=os.getuid(),layout=b/'share/layout',receipt=b/'run/layout.json',
   userdata=b/'userdata',cmdline=b/'cmdline',ui_lock=b/'var/lock',conf=b/'etc/update.conf',os_defaults=b/'share/os-update.conf',boot=lambda:self.boot,mounted=lambda p:self.mounted)
 def receipt(self,control,**fields):
  write(self.base/'run/layout.json',json.dumps({'schema':1,'layout':'ab-1','boot_id':'boot-1','booted':'a','control':control,'written_at':1,**fields}).encode())
 def facts(self):f=self.backend.os_layout();self.assertIs(f['hardware_qualified'],False);return f['layout'],f['admitted'],f['reason']
 def test_admitted_only_with_every_root_fact(self):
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
 def test_delta_library_is_pinned_before_os_status_or_install(self):
  self.delta.write_bytes(b'# changed library\n')
  self.assertEqual(self.backend.os_layout()['reason'],'updater_mismatch')
  with mock.patch.object(P.subprocess,'run')as command:
   with self.assertRaisesRegex(P.UpdateError,'update_backend_mismatch'):self.backend.os_cli('status-json')
   command.assert_not_called()
 def test_os_cli_runs_held_pinned_inodes_with_held_libraries(self):
  seen={}
  def run(args,**kw):
   seen['args']=args;seen['env']=kw['env'];seen['fds']=kw['pass_fds']
   seen['bytes']=[Path('/proc/self/fd/'+str(f)).read_bytes()for f in kw['pass_fds']]
   return subprocess.CompletedProcess(args,0,b'{"x":1}',b'')
  with mock.patch.object(P.subprocess,'run',side_effect=run):self.assertEqual(self.backend.os_cli('status-json'),(0,{'x':1}))
  self.assertEqual(seen['args'][:3],['/usr/bin/python3','-I','-B']);self.assertEqual(seen['args'][4:],['status','--json'])
  self.assertEqual(seen['bytes'],[self.osu.read_bytes(),self.ui.read_bytes(),self.abctl.read_bytes(),self.delta.read_bytes()])
  self.assertEqual(seen['env']['LUMENOS_UPDATE_LIB'],'/proc/self/fd/'+str(seen['fds'][1]));self.assertEqual(seen['env']['LUMENOS_ABCTL_LIB'],'/proc/self/fd/'+str(seen['fds'][2]))
  self.assertEqual(set(seen['env']),{'PATH','LANG','LUMENOS_UPDATE_LIB','LUMENOS_ABCTL_LIB','LUMENOS_OS_DELTA_LIB'},'no device, userdata or channel override reaches the updater')
  self.assertEqual(seen['env']['LUMENOS_OS_DELTA_LIB'],'/proc/self/fd/'+str(seen['fds'][3]))
  for f in seen['fds']:
   with self.assertRaises(OSError):os.fstat(f)
  with mock.patch.object(P.subprocess,'run',side_effect=run):self.backend.os_cli('install')
  self.assertEqual(seen['args'][4:],['apply','--now'])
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
 def test_backend_executes_only_verified_held_updater_and_refuses_tamper(self):
  updater=self.base/'updater';updater.write_bytes(b'# synthetic updater\n');updater.chmod(0o644)
  manifest=self.base/'backend.json';manifest.write_text(json.dumps({'schema':1,'bytes':updater.stat().st_size,'sha256':hashlib.sha256(updater.read_bytes()).hexdigest()}));manifest.chmod(0o644)
  backend=P.Backend(updater=updater,metadata=manifest,owner=os.getuid());seen=[]
  def run(args,**kw):
   self.assertEqual(args[:3],['/usr/bin/python3','-I','-B']);self.assertEqual(args[4:],['status','--component','ui']);self.assertFalse(kw.get('shell',False));seen.append(kw['pass_fds'][0]);self.assertEqual(Path(args[3]).read_bytes(),updater.read_bytes());return subprocess.CompletedProcess(args,0,b'{"installed":null,"state":{}}',b'')
  with mock.patch.object(P.subprocess,'run',side_effect=run):self.assertIsNone(backend.status()['installed'])
  with self.assertRaises(OSError):os.fstat(seen[0])
  updater.write_bytes(b'# changed updater\n')
  with mock.patch.object(P.subprocess,'run')as command:
   with self.assertRaisesRegex(P.UpdateError,'update_backend_mismatch'):backend.status()
   command.assert_not_called()
 def test_settings_use_fixed_argv_bounded_stdin_and_honest_error_category(self):
  value={'expected_revision':0,'components':{'ui':{'auto_install':False,'install_hours':'02-05'},'os':{'auto_install':False,'install_hours':'02-05'}}}
  reply={'schema':1,'automatic':{},'developer':{},'fingerprints':{},'installed_origin':{}}
  raw=('import sys,json\nassert sys.argv[1:]==["settings-automatic"]\n'
       'assert json.load(sys.stdin)=='+repr(value)+'\nprint('+repr(json.dumps(reply))+')\n').encode()
  updater=write(self.base/'settings-updater',raw)
  meta=write(self.base/'settings-pins.json',json.dumps({'schema':1,**pin(updater)}).encode())
  backend=P.Backend(updater=updater,metadata=meta,owner=os.getuid())
  self.assertEqual(backend.settings('settings-automatic',value),reply)
  updater.write_bytes(b'import json,sys\nprint(json.dumps({"error":"update_settings_conflict"}))\nsys.exit(1)\n')
  meta.write_text(json.dumps({'schema':1,**pin(updater)}))
  with self.assertRaisesRegex(P.UpdateError,'update_settings_conflict'):backend.settings('settings-automatic',value)
 def test_rejected_settings_input_closes_owned_script_fd_without_spawning(self):
  fd=self.backend.held(self.ui,self.backend.pins())
  with mock.patch.object(P.subprocess,'run')as run:
   with self.assertRaises(P.UpdateError):self.backend.execute(fd,{},['settings-automatic'],15,(0,),input_raw=b'x'*32769)
   run.assert_not_called()
  with self.assertRaises(OSError):os.fstat(fd)
 def test_peer_and_protocol_reject_untrusted_uid_and_extra_fields(self):
  H=load('updates_helper_test',BASE/'update-helper.py');self.assertFalse(H.peer_allowed(0,1000));self.assertTrue(H.peer_allowed(1000,1000))
  for op in ('status','check','install','os-check','os-install'):self.assertEqual(H.decode(json.dumps({'op':op}).encode()+b'\n'),{'op':op})
  settings={'op':'settings-developer','expected_revision':0,'enabled':True,'components':{'ui':{'ca':'x'*1500},'os':None}}
  self.assertEqual(H.decode(json.dumps(settings).encode()+b'\n'),settings)
  for bad in (settings|{'namespace':'other'},settings|{'expected_revision':True},settings|{'enabled':1}):
   with self.assertRaises(H.P.UpdateError):H.decode(json.dumps(bad).encode()+b'\n')
  for value in (b'{"op":"check","op":"install"}\n',b'{"op":"check","url":"x"}\n',b'{}\n',b'x'*1025,b'{"op":"os-install","unit":"x"}\n',b'{"op":"reboot"}\n'):
   with self.assertRaises(H.P.UpdateError):H.decode(value)
 def test_units_are_fixed_and_os_units_need_the_ab_marker(self):
  for op,unit in P.UNITS.items():
   text=(BASE/unit).read_text();self.assertIn('ExecStart=/usr/bin/python3 -I /usr/local/lib/lumenos-control/update-worker.py '+op+'\n',text)
   if op in P.OS_OPS:self.assertIn('ConditionPathExists=/usr/share/lumenos/layout\n',text)
  self.assertIn('PrivateDevices=yes',(BASE/'lumenos-control-os-check.service').read_text())
  # Every unit that runs an updater mutation can create and keep the shared mutation lock's tmpfs dir.
  for unit in [BASE/u for u in P.UNITS.values()]+[ROOT/'services/lumenos-update/lumenos-update.service',ROOT/'services/lumenos-ab/lumenos-os-update.service',ROOT/'services/lumenos-ab/lumenos-boot-ok.service']:
   text=unit.read_text()
   for line in ('RuntimeDirectory=lumenos-update\n','RuntimeDirectoryMode=0700\n','RuntimeDirectoryPreserve=yes\n'):self.assertIn(line,text,unit.name)
  boot_ok=(ROOT/'services/lumenos-ab/lumenos-boot-ok.service').read_text()
  self.assertIn('Restart=on-failure\n',boot_ok);self.assertIn('RestartPreventExitStatus=1 2\n',boot_ok,'only a busy lock (75) is retried')
  self.assertIn('ExecStart=/usr/bin/python3 -I /usr/local/lib/lumenos-control/update-helper.py\n',(BASE/'lumenos-control-updates@.service').read_text())
if __name__=='__main__':unittest.main()
