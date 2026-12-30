"""Offline contracts only: no QEMU, filesystem image, service, credential or network action."""
import copy
import hashlib
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
def load(name,path):
    loader=importlib.machinery.SourceFileLoader(name,str(ROOT/path));spec=importlib.util.spec_from_loader(name,loader)
    value=importlib.util.module_from_spec(spec);loader.exec_module(value);return value
H=load('real_upgrade_host','tests/qemu-owner-units.py')
C=load('real_upgrade_contract','tests/qemu-owner-units/guest/upgrade-contract.py')

class Policy(unittest.TestCase):
    def unit(self):return {'Result':'success','ExecMainStatus':'0','ExecMainStartTimestampMonotonic':'123','InvocationID':'a'*32}
    def fact(self,digest,mode):return {'exists':True,'mode':oct(0o100000|mode),'uid':0,'nlink':1,'size':123,'sha256':digest}
    def snapshot(self):
        return {'unit':self.unit(),'target':self.fact('b'*64,0o755),'source':self.fact('c'*64,0o755),
                'dropins':{name:self.fact(digest,0o644) for name,digest in C.DROPINS.items()}}
    def test_admitted_previous_bytes_survive_even_when_next_source_differs(self):
        snap=self.snapshot();self.assertTrue(C.policy_ok(snap,'b'*64));self.assertFalse(C.policy_ok(snap,'c'*64))
        for key,value in (('uid',1000),('nlink',2),('mode','0o100775'),('sha256','d'*64)):
            bad=copy.deepcopy(snap);bad['target'][key]=value;self.assertFalse(C.policy_ok(bad,'b'*64))
    def test_successful_unit_must_really_have_executed_this_boot(self):
        for key,value in (('Result','dependency'),('ExecMainStatus','1'),('ExecMainStartTimestampMonotonic','0'),('InvocationID','')):
            snap=self.snapshot();snap['unit'][key]=value;self.assertFalse(C.policy_ok(snap,'b'*64))
        for unit in (None,{}, {'ConditionResult':'no','Result':'success'}):self.assertFalse(C.executed(unit))
    def test_dropins_are_exact_and_each_required(self):
        for name in C.DROPINS:
            snap=self.snapshot();snap['dropins'][name]['sha256']='0'*64;self.assertFalse(C.policy_ok(snap,'b'*64))
            snap=self.snapshot();del snap['dropins'][name];self.assertFalse(C.policy_ok(snap,'b'*64))
        for snap in (None,{}, {'unit':None,'target':None,'dropins':None}):self.assertFalse(C.policy_ok(snap,'b'*64))
    def test_judgment_is_not_a_stale_status_or_unrun_dependency(self):
        block={'active':'b','trial':None};self.assertTrue(C.judged(self.unit(),block,'b','b'))
        self.assertFalse(C.judged({'ConditionResult':'no'},block,'b','b'))
        self.assertFalse(C.judged(self.unit(),{'active':'a','trial':'b'},'b','b'))
        self.assertFalse(C.judged(self.unit(),block,'a','b'))
    def test_unknown_policy_requires_actual_unhealthy_judgment(self):
        unit=self.unit();unit.update(Result='exit-code',ExecMainStatus='2')
        policy={'Result':'exit-code'};document={'result':'reboot-refused','last_error':'update policy safeguards failed'};block={'active':'a','trial':'b'}
        self.assertTrue(C.unhealthy_judged(unit,policy,document,block,'b'))
        self.assertFalse(C.unhealthy_judged({},policy,document,block,'b'))
        self.assertFalse(C.unhealthy_judged(unit,{'Result':'success'},document,block,'b'))
        self.assertFalse(C.unhealthy_judged(unit,policy,document,{'active':'b','trial':None},'b'))
        self.assertFalse(C.unhealthy_judged(unit,policy,{'result':'committed'},block,'b'))
    def test_canonical_version_core(self):
        self.assertEqual(C.core('0.7.3-dev.20261230.1'),(0,7,3))
        for text in ('00.7.3','0.07.3','0.7','1.2.3.4',None):
            with self.assertRaises(ValueError):C.core(text)

class Host(unittest.TestCase):
    def test_source_identity_covers_shared_contract_and_model_dependencies(self):
        files=H.source_identity()['harness_files']
        for name in ('tests/qemu-owner-units/guest/upgrade-contract.py','tests/qemu-owner-units/guest/poison-policy.py',
                     'tests/qemu-owner-units/guest/qemu-policy-poison.service','tests/test_ab_uboot_sandbox.py',
                     'services/lumenos-ab/lumenos-abctl','image/ab/make-boot-script.py'):
            self.assertEqual(files[name],hashlib.sha256((ROOT/name).read_bytes()).hexdigest())
    def test_next_slot_metadata_is_never_the_previous_image(self):
        before={'slot':{'version':'0.7.1','files':{'root.img':{'bytes':10,'sha256':'1'*64}}}}
        after={'slot':{'version':'0.7.3','files':{'root.img':{'bytes':20,'sha256':'2'*64}}}}
        result=H.developer_slot(after,'0.7.3-dev.20261230.1')
        self.assertEqual(result['files']['root.img'],after['slot']['files']['root.img'])
        self.assertNotEqual(result['files']['root.img'],before['slot']['files']['root.img'])
        self.assertEqual(after['slot']['version'],'0.7.3')
        source=(ROOT/'tests/qemu-owner-units.py').read_text()
        self.assertIn("developer_fixtures(work, report['dev_image']",source)
        self.assertIn('developer next-image pin mismatch',source)
    def test_previous_release_and_fallback_are_exact_known_artifact_inputs(self):
        image={'slot':{'version':'0.7.2'},'matches_reference':[]}
        with self.assertRaises(ValueError):H.require_reviewed_previous(image,json.loads((ROOT/'tests/qemu-owner-units/fixture.json').read_text()))
        image['matches_reference']=['lumenos-os-0.7.1 (reviewed release)']
        with self.assertRaises(ValueError):H.require_reviewed_previous(image,json.loads((ROOT/'tests/qemu-owner-units/fixture.json').read_text()))
        image['matches_reference']=['lumenos-os-0.7.2 (708c4bc reviewed release)'];H.require_reviewed_previous(image,json.loads((ROOT/'tests/qemu-owner-units/fixture.json').read_text()))
        fixture=json.loads((ROOT/'tests/qemu-owner-units/fixture.json').read_text())
        for version in ('0.7.1','0.7.2'):
            pins=next(v for k,v in fixture['reference_images'].items() if k.startswith('lumenos-os-'+version+' ('))
            self.assertEqual(set(pins),{*H.SLOT_FILES,'slot.json'})
    def test_original_artifact_and_derived_developer_metadata_stay_separate(self):
        image={'slot':{'version':'0.7.3','tag':'lumenos-os-0.7.3','files':{'root.img':{'sha256':'a'*64,'bytes':1}}},'sha256':{'slot.json':'b'*64}}
        fixture={'slot_json_sha256':'c'*64,'channel':{'version':'0.7.3-dev.20261230.1','tag':'lumenos-os-0.7.3-dev.20261230.1'}}
        value=H.artifact_relation(image,fixture)
        self.assertEqual(value['original_next_slot_json_sha256'],'b'*64)
        self.assertEqual(value['derived_developer_slot_json_sha256'],'c'*64)
        self.assertEqual(value['original_next_payloads'],image['slot']['files'])
        self.assertFalse(value['stable_channel_install_qualified'])
    def test_previous_metadata_with_next_bytes_refuses_before_key_or_signing_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);(work/'dev-image').mkdir();pins={}
            for name in H.SLOT_FILES:
                data=('next-'+name).encode();(work/'dev-image'/name).write_bytes(data)
                pins[name]={'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
            image={'slot':{'files':pins}};H.validate_next_payloads(work,image)
            previous=copy.deepcopy(image);previous['slot']['files']['root.img']['sha256']='0'*64
            with patch.object(H.subprocess,'run') as execute,self.assertRaisesRegex(ValueError,'pin mismatch'):
                H.developer_fixtures(work,previous,{},8443)
            execute.assert_not_called();self.assertFalse((work/'keys').exists())
    def test_old_root_trial_is_counted_and_keeps_next_active_until_judged(self):
        A=H.U.A;size=4<<20;rows={}
        for off,seq in zip(A.copy_offsets(size),(9,10)):
            rows[H.U.DATA_LBA*512+off]=A.pack(b'b',b'\0',0,seq)
        class Memory:
            def read(self,offset,length):return rows[offset]
            def write(self,offset,value):rows[offset]=value
        disk=Memory();value=H.arm_old_trial(A,disk,size)
        self.assertEqual(value['armed']['state']['active'],'b');self.assertEqual(value['armed']['state']['trial'],'a')
        chosen,transition=H.emulate_boot_script(A,disk,size)
        self.assertEqual(chosen,'a');self.assertEqual(transition['after_boot_script']['state']['active'],'b')
        self.assertEqual(transition['after_boot_script']['state']['tries_left'],2)
    def test_tree_never_seeds_the_policy_it_is_meant_to_qualify(self):
        fixture=json.loads((ROOT/'tests/qemu-owner-units/fixture.json').read_text());fixture['upgrade']={'previous_version':'0.7.1','next_version':'0.7.3'}
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);(work/'image').mkdir()
            for name in (*H.SLOT_FILES,'slot.json'):(work/'image'/name).write_text('{}' if name=='slot.json' else 'synthetic, not an image')
            tree,_,_,guest=H.build_tree(work,fixture,'# previous config\n',{'url':'https://fixture.invalid/'},False)
            etc=tree/'data/etc/upper'
            self.assertFalse((etc/'lumenos/update-dispatch').exists())
            self.assertFalse((etc/'systemd/system/lumenos-boot-ok.service.d/10-owner-update-policy.conf').exists())
            for unit in ('lumenos-update','lumenos-os-update'):
                self.assertFalse((etc/'systemd/system'/(unit+'.service.d/50-owner-automatic-policy.conf')).exists())
            self.assertEqual(guest['upgrade'],fixture['upgrade'])
            self.assertTrue((etc/'lumenos-qemu-test/upgrade-contract.py').is_file())
    def test_real_inactive_fallback_bytes_replace_slot_placeholders(self):
        fixture=json.loads((ROOT/'tests/qemu-owner-units/fixture.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);(work/'image').mkdir();fallback=work/'real-fallback';fallback.mkdir()
            for name in (*H.SLOT_FILES,'slot.json'):
                (work/'image'/name).write_text('{}' if name=='slot.json' else 'next-placeholder')
                (fallback/name).write_text('{"version":"0.7.1"}' if name=='slot.json' else 'real fallback '+name)
            tree,_,_,_=H.build_tree(work,fixture,'# previous config\n',{},False,fallback_image=fallback)
            for name in (*H.SLOT_FILES,'slot.json'):
                self.assertEqual((tree/'slots/b'/name).read_bytes(),(fallback/name).read_bytes())
            self.assertEqual(json.loads((tree/'slots/b/slot.json').read_text())['version'],'0.7.1')
    def test_foreign_policy_is_only_an_explicit_trial_negative_fixture(self):
        script=(ROOT/'tests/qemu-owner-units/guest/poison-policy.py').read_text()
        unit=(ROOT/'tests/qemu-owner-units/guest/qemu-policy-poison.service').read_text()
        self.assertIn("phase='committed-foreign' if committed else 'trial'",script)
        self.assertIn('ConditionKernelCommandLine=lumenos.qemutest=trial',unit)
        self.assertIn('Before=lumenos-update-policy.service lumenos-boot-ok.service',unit)
        self.assertIn('inert comment',script)
        committed=(ROOT/'tests/qemu-owner-units/guest/qemu-policy-poison-committed.service').read_text()
        self.assertIn('ConditionKernelCommandLine=lumenos.qemutest=committed-foreign',committed)
        self.assertIn('poison-policy.py --committed',committed)
        self.assertIn('if not committed:subprocess.run',script)
    def test_old_root_trial_refuses_an_uncommitted_next_slot(self):
        with patch.object(H,'read_control',return_value=(b'',{'state':{'active':'a','trial':'b'}})):
            with self.assertRaises(ValueError):H.arm_old_trial(None,None,100)

if __name__=='__main__':unittest.main()

class PhaseVerdicts(unittest.TestCase):
    unit,fact,snapshot=Policy.unit,Policy.fact,Policy.snapshot
    UUID='12345678-1234-1234-1234-123456789abc'
    def upgrade(self):return {'previous_dispatch_sha256':'b'*64,'previous_version':'0.7.1','next_version':'0.7.3'}
    def entry(self,phase):
        slot={'seed':'a','install':'a','trial':'b','rollback':'a','committed-foreign':'b'}[phase]
        rows=[{'step':step,'verdict':'pass','mode':'owner' if step in ('os-check-developer','os-offer') else None} for step in C.REQUIRED[phase]]
        policy_step={'seed':'upgrade-previous-policy-produced-by-unit','install':'upgrade-previous-etc-still-installed','trial':'upgrade-next-policy-preserves-previous','rollback':'upgrade-old-root-policy-after-rollback','committed-foreign':None}[phase]
        snapshot=self.snapshot();snapshot['source']['sha256']='b'*64
        if policy_step:next(row for row in rows if row['step']==policy_step)['detail']=snapshot
        value={'phase':phase,'qemu':{'exit':0,'timed_out':False},'driver_crash':False,'evidence_errors':{},
               'summary':rows,'environment':{'boot':{'boot_id':self.UUID,'slot':slot},'control_identity':{'uid':988},'mirror_identity':{'uid':1000}},
               'boot_script':{'slot':slot},'driver_done':True,'done':{'phase':phase,'boot_id':self.UUID,'time':1000},
               'control_after_poweroff':{'state':{'active':slot,'trial':None,'tries_left':0}},'install_in_flight':False,'install_marker':None}
        if phase=='install':
            job={'id':'c'*32,'op':'os-install','boot':self.UUID,'phase':'queued','requested_at':990,'requested_mono':90,'finished_at':None,'outcome':None}
            reply={'ok':True,'peer':{'uid':988,'euid':988},'result':{'job':copy.deepcopy(job)}}
            value.update(driver_done=False,done=None,install_in_flight=True,
                         control_after_poweroff={'state':{'active':'a','trial':'b','tries_left':3}},
                         install_marker={'schema':2,'phase':'install','mode':'owner','op':'os-install','step':'os-install-developer','job':job,'owner_reply':reply,'owner_uid':988,
                                         'boot':{'boot_id':self.UUID,'slot':'a','uptime':'99.5'},'time':1000,'monotonic':100})
        return value
    def assert_refused(self,value):self.assertFalse(C.qualify_phase(value,self.upgrade())['pass'])
    def test_all_completed_phases_and_owner_reboot_install_qualify(self):
        entries=[self.entry(p) for p in ('seed','install','trial','rollback')]
        self.assertTrue(C.qualify_upgrade(entries,self.upgrade())['pass'])
    def test_missing_driver_cannot_pass_even_with_committed_control(self):
        for phase in ('seed','trial','rollback'):
            for field,value in (('summary',None),('summary',[]),('driver_done',False),('done',None),('done',{}),('environment',None)):
                row=self.entry(phase);row[field]=value;self.assert_refused(row)
    def test_hang_panic_crash_and_missing_transport_evidence_refuse(self):
        for phase in ('seed','install','trial','rollback'):
            for qemu in ({},{'exit':0},{'exit':1,'timed_out':False},{'exit':0,'timed_out':True},{'exit':False,'timed_out':False}):
                row=self.entry(phase);row['qemu']=qemu;self.assert_refused(row)
            row=self.entry(phase);row['driver_crash']=True;self.assert_refused(row)
            row=self.entry(phase);row['evidence_errors']={'summary':'invalid JSON'};self.assert_refused(row)
    def test_every_critical_row_is_unique_and_pass(self):
        for phase in ('seed','install','trial','rollback'):
            for step in C.REQUIRED[phase]:
                row=self.entry(phase);row['summary']=[r for r in row['summary'] if r['step']!=step];self.assert_refused(row)
                row=self.entry(phase);next(r for r in row['summary'] if r['step']==step)['verdict']='SKIP';self.assert_refused(row)
            row=self.entry(phase);row['summary'].append(copy.deepcopy(row['summary'][0]));self.assert_refused(row)
    def test_any_failure_or_direct_unit_mode_refuses(self):
        for extra in ({'step':'unexpected','verdict':'FAIL'}, {'step':'hidden','verdict':'pass','mode':'unit-direct'}, {'step':'x-unit-direct','verdict':'pass'}):
            row=self.entry('trial');row['summary'].append(extra);self.assert_refused(row)
    def test_install_marker_must_be_fresh_owner_job_not_presence(self):
        for marker in (None,{},True,{'job':{}}):
            row=self.entry('install');row['install_marker']=marker;self.assert_refused(row)
        changes=(('phase','trial'),('mode','unit-direct'),('owner_uid',1000),('monotonic',1000),('monotonic',float('inf')),('monotonic',10**400))
        for field,value in changes:
            row=self.entry('install');row['install_marker'][field]=value;self.assert_refused(row)
        row=self.entry('install');row['install_marker']['boot']['boot_id']='00000000-0000-0000-0000-000000000000';self.assert_refused(row)
        row=self.entry('install');row['install_marker']['owner_reply']['ok']=False;self.assert_refused(row)
        row=self.entry('install');row['install_marker']['job']['id']='d'*32;self.assert_refused(row)
        row=self.entry('install');row['install_marker']['job']['phase']='done';self.assert_refused(row)
    def test_install_requires_exact_fresh_trial_control(self):
        for state in ({'active':'b','trial':None},{'active':'a','trial':None},{'active':'a','trial':'b','tries_left':2}):
            row=self.entry('install');row['control_after_poweroff']['state']=state;self.assert_refused(row)
        row=self.entry('install');row['driver_done']=True;row['done']={'phase':'install','boot_id':self.UUID,'time':1000};self.assert_refused(row)
        row['summary'].append({'step':'os-install-developer','verdict':'pass','mode':'owner'})
        row['summary'].append({'step':'failed-units-final-check','verdict':'pass'})
        self.assertTrue(C.qualify_phase(row,self.upgrade())['pass'])
    def test_missing_duplicate_or_reordered_phases_refuse(self):
        rows=[self.entry(p) for p in ('seed','install','trial','rollback')]
        for bad in (rows[:-1],rows+[rows[-1]],list(reversed(rows)),[]):self.assertFalse(C.qualify_upgrade(bad,self.upgrade())['pass'])
    def test_bounded_reader_rejects_empty_truncated_duplicate_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'evidence.json'
            for raw in (b'',b'{',b'{"a":1,"a":2}',b'{"a":NaN}',b'x'*100):
                path.write_bytes(raw);self.assertIsNotNone(H.read_evidence(path,64)[1])
            path.write_text('{"a":1}');self.assertEqual(H.read_evidence(path,64),({'a':1},None))
            link=Path(tmp)/'link';link.symlink_to(path);self.assertIsNotNone(H.read_evidence(link,64)[1])

class ReviewRegressions(unittest.TestCase):
    def fixture(self):return json.loads((ROOT/'tests/qemu-owner-units/fixture.json').read_text())
    def test_failed_units_are_exact_phase_case_and_policy_never_virtual(self):
        policy=self.fixture()['failed_unit_policy']
        good=C.failed_unit_classification(['lumenos-compositor.service','mirror-firstboot.service','ssh.service'],policy,'none','seed')
        self.assertTrue(good['valid']);self.assertFalse(good['unexpected'])
        self.assertTrue(all('UNQUALIFIED' in reason for reason in good['virtual'].values()))
        bad=C.failed_unit_classification(['lumenos-update-policy.service'],policy,'none','trial')
        self.assertEqual(bad['unexpected'],['lumenos-update-policy.service'])
        allowed=C.failed_unit_classification(['lumenos-update-policy.service'],policy,'policy-foreign','trial')
        self.assertFalse(allowed['unexpected']);self.assertIn('lumenos-update-policy.service',allowed['negative'])
        other=C.failed_unit_classification(['lumenos-update-policy.service'],policy,'policy-foreign','seed')
        self.assertTrue(other['unexpected'])
        changed=copy.deepcopy(policy);changed['virtual']['lumenos-update-policy.service']='UNQUALIFIED'
        self.assertFalse(C.failed_unit_classification([],changed,'none','seed')['valid'])
        self.assertTrue(C.failed_unit_classification(['unexpected.service'],policy,'none','seed')['unexpected'])
    def test_unknown_previous_never_uses_expected_equals_actual(self):
        value={'slot':{'version':'0.7.99'},'matches_reference':['lumenos-os-0.7.99 (fake)']}
        with self.assertRaises(ValueError):H.require_reviewed_previous(value,self.fixture())
        source=(ROOT/'tests/qemu-owner-units.py').read_text()
        self.assertNotIn('PREVIOUS_DISPATCH_HASHES',source)
        self.assertNotIn("=='0.7.2'",source)
    def inputs(self):
        snapshot={'unit':{'Result':'exit-code'},'target':{'exists':True,'mode':'0o100755','uid':0,'nlink':1,'size':100,'sha256':'d'*64}}
        unit={'Result':'exit-code','ExecMainStatus':'1','ExecMainStartTimestampMonotonic':'100','InvocationID':'a'*32}
        status={'phase':'failed','result':'unhealthy','last_error':'update policy safeguards failed'}
        owner={'ok':True,'result':{'os':{'state':'failed','progress':{'last_error':'Update safeguards refused unknown policy'}}}}
        poison={'fixture':'policy-foreign-committed','before':'b'*64,'after':'d'*64}
        block={'state':{'active':'b','trial':None,'tries_left':0,'seq':12}}
        observations=[{'control':copy.deepcopy(block),'jobs':{'rc':0,'out':''}} for _ in range(10)]
        masks={name:{'LoadState':'loaded'} for name in ('reboot.target','systemd-reboot.service')}
        return [snapshot,unit,status,owner,poison,'b'*64,block,copy.deepcopy(block),observations,masks,5.1]
    def test_owner_must_carry_reason_not_only_unavailable(self):
        self.assertTrue(C.owner_policy_reason(self.inputs()[3]))
        for reply in ({'ok':False,'error':'update policy failed'},{'ok':True,'result':{'os':{'state':'unavailable'}}},
                      {'ok':True,'result':{'os':{'state':'unavailable','reason':'boot_check_pending'}}}):self.assertFalse(C.owner_policy_reason(reply))
    def test_poison_record_must_bind_actual_guard_and_baseline(self):
        args=self.inputs();self.assertTrue(C.poison_matches(args[0],args[4],args[5]))
        for poison in (None,{}, {'fixture':'policy-foreign','before':'c'*64,'after':'d'*64}):self.assertFalse(C.poison_matches(args[0],poison,args[5]))
        args[0]['target']['sha256']='e'*64;self.assertFalse(C.poison_matches(args[0],args[4],args[5]))
    def test_committed_foreign_has_no_masks_no_reboot_and_no_control_change(self):
        args=self.inputs();self.assertTrue(C.committed_foreign_ok(*args))
        for index,alter in ((8,lambda rows:rows[0]['jobs'].update(out='123 reboot.target start waiting')),
                            (7,lambda block:block['state'].update(seq=13)),
                            (9,lambda masks:masks['reboot.target'].update(LoadState='masked')),
                            (3,lambda reply:reply['result']['os'].update(progress={})),
                            (4,lambda poison:poison.update(after='e'*64))):
            bad=copy.deepcopy(args);alter(bad[index]);self.assertFalse(C.committed_foreign_ok(*bad))
        bad=copy.deepcopy(args);bad[-1]=0;self.assertFalse(C.committed_foreign_ok(*bad))
    def test_committed_fixture_never_runtime_masks_reboot(self):
        source=(ROOT/'tests/qemu-owner-units/guest/poison-policy.py').read_text()
        self.assertIn('if not committed:subprocess.run',source)
        unit=(ROOT/'tests/qemu-owner-units/guest/qemu-policy-poison-committed.service').read_text()
        self.assertIn('poison-policy.py --committed',unit)
        self.assertIn('lumenos.qemutest=committed-foreign',unit)
    def test_old_version_alone_is_not_a_committed_owner_view(self):
        reply={'ok':True,'result':{'os':{'installed':'0.7.1','state':'committed'}}}
        self.assertTrue(C.rollback_owner_ok(reply,'0.7.1'))
        for state in ('available','unavailable','boot-check-pending',None):
            reply['result']['os']['state']=state;self.assertFalse(C.rollback_owner_ok(reply,'0.7.1'))
    def test_report_declares_preservation_clean_seed_and_fresh_next_gap(self):
        source=(ROOT/'tests/qemu-owner-units.py').read_text()
        for field in ('next_must_preserve_baseline_guard','seed_history','fresh_next_boot_covered','fresh_next_gate','automatic_failed_trial_rollback_covered'):
            self.assertIn(field,source)
        driver=(ROOT/'tests/qemu-owner-units/guest/owner-driver.py').read_text()
        self.assertIn('rollback_owner_ok(reply',driver)
