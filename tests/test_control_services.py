"""Services control is tested with a fake systemd backend; never touches host services."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
P=load('service_policy_test',BASE/'service_policy.py')

class Backend:
    def __init__(self):self.calls=[];self.rows={};self.fail=None
    def status(self,unit):
        return dict(self.rows.get(unit,{'LoadState':'loaded','ActiveState':'inactive','SubState':'dead','UnitFileState':'disabled','ActiveEnterTimestamp':'','ExecMainStatus':'0','NRestarts':'0'}))
    def command(self,op,unit):
        self.calls.append((op,unit))
        if op==self.fail:raise P.ServiceError('service_command_failed')
        row=self.rows.setdefault(unit,self.status(unit))
        if op in ('enable','disable'):row['UnitFileState']='enabled'if op=='enable'else 'disabled'
        if op in ('start','restart','stop'):row.update(ActiveState='inactive'if op=='stop'else 'active',SubState='dead'if op=='stop'else 'running')

class Services(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name)
        self.registry=P.load_registry(BASE/'services',owner=os.getuid(),check_ancestors=False)
        self.backend=Backend();self.manager=P.Manager(self.registry,backend=self.backend,markers=self.base/'markers',state=self.base/'state',owner=os.getuid())
    def request(self,op,id='motion',**kw):return self.manager.dispatch({'op':op,'id':id,**kw})
    def test_registry_denies_critical_units_bad_ids_paths_and_unknown_fields(self):
        row=dict(self.registry['motion'])
        for patch in ({'id':'../motion'},{'unit':'lumenos-control.service'},{'unit':'sshd.service'},{'unit':'lumenos-kiosk@x.service'},{'requires':['/etc/passwd']},{'shell':'true'},{'uses':[]}):
            with self.subTest(patch=patch),self.assertRaises(P.ServiceError):P.validate_entry({**row,**patch},'motion')
        with self.assertRaises(P.ServiceError):self.request('start','control')
        with self.assertRaises(P.ServiceError):self.manager.dispatch({'op':'status','id':'motion','unit':'sshd.service'})
        self.assertEqual(self.backend.calls,[])
    def test_real_units_match_registered_gate_and_camera_flags(self):
        sources={'motion':ROOT/'rootfs/overlay/etc/systemd/system/lumenos-motion.service','lightsensor':ROOT/'rootfs/overlay/etc/systemd/system/lumenos-lightsensor.service',
                 'dim':ROOT/'services/lumenos-dim/lumenos-dim.service','presence-cam':ROOT/'services/lumenos-dim/lumenos-presence-cam.service'}
        for id,path in sources.items():
            row=self.registry[id];self.assertIn('ConditionPathExists=/etc/lumenos/sensors/'+P.MARKERS[row['requires'][0]],path.read_text())
            if id!='dim':self.assertIn('camera',row['uses'])
    def test_off_manual_automatic_and_stop_restart(self):
        self.assertEqual(self.request('status')['mode'],'off')
        with self.assertRaisesRegex(P.ServiceError,'service_is_off'):self.request('start')
        self.request('mode',mode='manual');self.assertEqual(self.request('status')['mode'],'manual');self.assertEqual(self.backend.calls,[('disable','lumenos-motion.service')])
        self.request('start');self.assertEqual(self.request('status')['active'],'active')
        self.request('mode',mode='manual');self.assertEqual(self.request('status')['active'],'active')
        self.request('restart');self.request('stop');self.assertEqual(self.request('status')['mode'],'manual')
        self.request('mode',mode='automatic');self.assertEqual(self.request('status')['mode'],'automatic');self.assertEqual(self.request('status')['active'],'active')
        self.request('mode',mode='off');self.assertEqual(self.request('status')['mode'],'off');self.assertFalse((self.base/'markers'/P.MARKERS['motion-marker']).exists())
        events=[json.loads(x)for x in (self.base/'state/audit.jsonl').read_text().splitlines()];self.assertTrue(any(x['event']=='service.intent'for x in events));self.assertTrue(any(x['event']=='service.result'for x in events))
    def test_conflict_refuses_without_touching_other_feeder(self):
        self.request('mode',mode='automatic');before=list(self.backend.calls)
        with self.assertRaisesRegex(P.ServiceError,'service_conflict'):self.request('mode','presence-cam',mode='automatic')
        self.assertEqual(self.backend.calls,before)
    def test_partial_failure_reports_truth_and_never_says_off_if_running(self):
        self.request('mode',mode='automatic');self.backend.fail='stop'
        with self.assertRaises(P.ServiceError):self.request('mode',mode='off')
        row=self.request('status');self.assertEqual(row['active'],'active');self.assertTrue(row['requires_ok']);self.assertEqual(row['mode'],'manual')
    def test_gate_symlink_and_registry_symlink_are_refused(self):
        self.manager._directories();(self.base/'markers'/P.MARKERS['motion-marker']).symlink_to(self.base/'elsewhere')
        with self.assertRaises(P.ServiceError):self.request('mode',mode='manual')
        folder=self.base/'registry';folder.mkdir();(folder/'motion.json').symlink_to(BASE/'services/motion.json')
        with self.assertRaises(P.ServiceError):P.load_registry(folder,owner=os.getuid(),check_ancestors=False)
    def test_failed_start_is_not_success_and_missing_unit_cannot_be_activated(self):
        self.backend.fail='start'
        with self.assertRaises(P.ServiceError):self.request('mode',mode='automatic')
        self.backend.rows['lumenos-motion.service']={'LoadState':'not-found'};before=list(self.backend.calls)
        with self.assertRaisesRegex(P.ServiceError,'service_unavailable'):self.request('mode',mode='off')
        self.assertEqual(before,self.backend.calls)
    def test_rate_limit_is_shared_across_manager_instances(self):
        for _ in range(12):self.request('mode','dim',mode='manual')
        other=P.Manager(self.registry,backend=self.backend,markers=self.base/'markers',state=self.base/'state',owner=os.getuid())
        with self.assertRaisesRegex(P.ServiceError,'service_rate_limited'):other.dispatch({'op':'mode','id':'dim','mode':'manual'})
    def test_helper_peer_and_protocol_boundaries(self):
        H=load('services_helper_test',BASE/'service-helper.py')
        self.assertFalse(H.peer_allowed(0,123));self.assertTrue(H.peer_allowed(123,123))
        for raw in (b'{}\n',b'{"op":"status","op":"start","id":"motion"}\n',b'x'*4097,b'{"op":"start","id":"motion"}\n{}\n'):
            with self.subTest(raw=raw[:30]),self.assertRaises(P.ServiceError):H.decode(raw)

if __name__=='__main__':unittest.main()
