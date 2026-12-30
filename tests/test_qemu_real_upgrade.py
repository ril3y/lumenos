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
        with self.assertRaises(ValueError):H.require_reviewed_previous(image)
        image['matches_reference']=['lumenos-os-0.7.1 (reviewed release)']
        with self.assertRaises(ValueError):H.require_reviewed_previous(image)
        image['matches_reference']=['lumenos-os-0.7.2 (708c4bc reviewed release)'];H.require_reviewed_previous(image)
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
        self.assertIn('lumenos.qemutest=trial',script)
        self.assertIn('ConditionKernelCommandLine=lumenos.qemutest=trial',unit)
        self.assertIn('Before=lumenos-update-policy.service lumenos-boot-ok.service',unit)
        self.assertIn('inert comment',script)
    def test_old_root_trial_refuses_an_uncommitted_next_slot(self):
        with patch.object(H,'read_control',return_value=(b'',{'state':{'active':'a','trial':'b'}})):
            with self.assertRaises(ValueError):H.arm_old_trial(None,None,100)

if __name__=='__main__':unittest.main()
