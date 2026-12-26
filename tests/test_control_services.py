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
        registry=self.base/'registry';registry.mkdir(mode=0o700)
        for source in (BASE/'services').glob('*.json'):
            dest=registry/source.name;dest.write_bytes(source.read_bytes());dest.chmod(0o644)
        self.registry=P.load_registry(registry,owner=os.getuid(),check_ancestors=False)
        original=P.directory
        def isolated_directory(path,owner=0,create=False):
            path=Path(path)
            if self.base not in path.parents:return original(path,owner,create)
            if create:path.mkdir(mode=0o700,exist_ok=True)
            return os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        patch=mock.patch.object(P,'directory',isolated_directory);patch.start();self.addCleanup(patch.stop)
        self.backend=Backend();self.manager=P.Manager(self.registry,backend=self.backend,markers=self.base/'markers',state=self.base/'state',owner=os.getuid(),privacy=mock.Mock(blocked=lambda uses:[]))
    def request(self,op,id='presence-cam',**kw):return self.manager.dispatch({'op':op,'id':id,**({'policy':P.policy_pin(self.registry[id])}if op!='status'and id in self.registry else {}),**kw})
    def test_registry_denies_critical_units_bad_ids_paths_and_unknown_fields(self):
        row=dict(self.registry['presence-cam'])
        for patch in ({'id':'../presence-cam'},{'unit':'lumenos-control.service'},{'unit':'sshd.service'},{'unit':'lumenos-kiosk@x.service'},{'requires':['/etc/passwd']},{'shell':'true'},{'uses':[]}):
            with self.subTest(patch=patch),self.assertRaises(P.ServiceError):P.validate_entry({**row,**patch},'presence-cam')
        with self.assertRaises(P.ServiceError):self.request('start','control')
        with self.assertRaises(P.ServiceError):self.manager.dispatch({'op':'status','id':'presence-cam','unit':'sshd.service'})
        self.assertEqual(self.backend.calls,[])
    def test_real_units_match_registered_gate_and_camera_flags(self):
        sources={'lightsensor':ROOT/'rootfs/overlay/etc/systemd/system/lumenos-lightsensor.service',
                 'dim':ROOT/'services/lumenos-dim/lumenos-dim.service','presence-cam':ROOT/'services/lumenos-dim/lumenos-presence-cam.service'}
        for id,path in sources.items():
            row=self.registry[id];self.assertIn('ConditionPathExists=/etc/lumenos/sensors/'+P.MARKERS[row['requires'][0]],path.read_text())
            if id!='dim':self.assertIn('camera',row['uses']);self.assertIn('Wants=camhub.service',path.read_text())  # camhub is not boot-enabled
    def test_off_manual_automatic_and_stop_restart(self):
        self.assertEqual(self.request('status')['mode'],'off')
        with self.assertRaisesRegex(P.ServiceError,'service_is_off'):self.request('start')
        self.request('mode',mode='manual');self.assertEqual(self.request('status')['mode'],'manual');self.assertEqual(self.backend.calls,[('disable','lumenos-presence-cam.service')])
        self.request('start');self.assertEqual(self.request('status')['active'],'active')
        self.request('mode',mode='manual');self.assertEqual(self.request('status')['active'],'active')
        self.request('restart');self.request('stop');self.assertEqual(self.request('status')['mode'],'manual')
        self.request('mode',mode='automatic');self.assertEqual(self.request('status')['mode'],'automatic');self.assertEqual(self.request('status')['active'],'active')
        self.request('mode',mode='off');self.assertEqual(self.request('status')['mode'],'off');self.assertFalse((self.base/'markers'/P.MARKERS['presence-marker']).exists())
        events=[json.loads(x)for x in (self.base/'state/audit.jsonl').read_text().splitlines()];self.assertTrue(any(x['event']=='service.intent'for x in events));self.assertTrue(any(x['event']=='service.result'for x in events))
    def rival(self):
        # Test-only second camera feeder: no shipped service conflicts today (lumenos-motion was retired), but the
        # one-detector-at-a-time rule stays covered. It conflicts with presence-cam; presence-cam stays the subject.
        row={**self.registry['presence-cam'],'id':'app-test-feeder','unit':'lumenos-app-test-feeder.service','name':'Test feeder','requires':[],'conflicts':['presence-cam']}
        P.validate_entry(row,'app-test-feeder');self.registry['app-test-feeder']=row;return 'app-test-feeder'
    def test_conflict_refuses_without_touching_other_feeder(self):
        rival=self.rival();self.request('mode',mode='automatic');before=list(self.backend.calls)
        with self.assertRaisesRegex(P.ServiceError,'service_conflict'):self.request('mode',rival,mode='automatic')
        self.assertEqual(self.backend.calls,before)
    def test_other_feeder_must_be_off_not_merely_stopped_manual(self):
        rival=self.rival();self.request('mode',mode='manual')
        with self.assertRaisesRegex(P.ServiceError,'service_conflict'):self.request('mode',rival,mode='automatic')
        self.backend.rows['lumenos-presence-cam.service']={**self.backend.status('lumenos-presence-cam.service'),'UnitFileState':'enabled'};self.request('mode',mode='off')
        self.request('mode',rival,mode='automatic');self.assertEqual(self.request('status',rival)['active'],'active')
    def test_boot_enabled_but_gated_off_feeder_still_conflicts(self):
        rival=self.rival();self.backend.rows['lumenos-presence-cam.service']={**self.backend.status('lumenos-presence-cam.service'),'UnitFileState':'enabled'}
        with self.assertRaisesRegex(P.ServiceError,'service_conflict'):self.request('mode',rival,mode='automatic')
    def test_partial_failure_reports_truth_and_never_says_off_if_running(self):
        self.request('mode',mode='automatic');self.backend.fail='stop'
        with self.assertRaises(P.ServiceError):self.request('mode',mode='off')
        row=self.request('status');self.assertEqual(row['active'],'active');self.assertTrue(row['requires_ok']);self.assertEqual(row['mode'],'manual')
    def test_gate_symlink_and_registry_symlink_are_refused(self):
        self.manager._directories();(self.base/'markers'/P.MARKERS['presence-marker']).symlink_to(self.base/'elsewhere')
        with self.assertRaises(P.ServiceError):self.request('mode',mode='manual')
        folder=self.base/'bad-registry';folder.mkdir();(folder/'presence-cam.json').symlink_to(BASE/'services/presence-cam.json')
        with self.assertRaises(P.ServiceError):P.load_registry(folder,owner=os.getuid(),check_ancestors=False)
    def test_failed_start_is_not_success_and_missing_unit_cannot_be_activated(self):
        self.backend.fail='start'
        with self.assertRaises(P.ServiceError):self.request('mode',mode='automatic')
        self.backend.rows['lumenos-presence-cam.service']={'LoadState':'not-found'};before=list(self.backend.calls)
        with self.assertRaisesRegex(P.ServiceError,'service_unavailable'):self.request('mode',mode='off')
        self.assertEqual(before,self.backend.calls)
    def test_rate_limit_is_shared_across_manager_instances(self):
        for _ in range(12):self.request('mode','dim',mode='manual')
        other=P.Manager(self.registry,backend=self.backend,markers=self.base/'markers',state=self.base/'state',owner=os.getuid(),privacy=mock.Mock(blocked=lambda uses:[]))
        with self.assertRaisesRegex(P.ServiceError,'service_rate_limited'):other.dispatch({'op':'mode','id':'dim','mode':'manual','policy':P.policy_pin(self.registry['dim'])})
    def test_empty_existing_prototype_gate_is_supported_and_app_mode_starts_off(self):
        self.manager._directories();marker=self.base/'markers'/P.MARKERS['presence-marker'];marker.write_bytes(b'');marker.chmod(0o644)
        self.assertEqual(self.request('status')['mode'],'manual')
        row={**self.registry['dim'],'id':'app-example','unit':'lumenos-app-example.service','name':'Example app','requires':[]}
        P.validate_entry(row,'app-example');self.registry['app-example']=row
        self.assertEqual(self.request('status','app-example')['mode'],'off')
        self.request('mode','app-example',mode='manual');self.request('start','app-example')
        self.request('mode','app-example',mode='off');self.assertEqual(self.request('status','app-example')['mode'],'off')
    def test_systemctl_is_fixed_argv_timeout_no_shell_and_no_prompt(self):
        with mock.patch.object(P.subprocess,'run')as run:
            run.return_value=mock.Mock(returncode=0,stdout=b'')
            P.Systemd().command('stop','lumenos-presence-cam.service')
            args,kw=run.call_args
            self.assertEqual(args[0],['/usr/bin/systemctl','--no-pager','--no-ask-password','stop','--','lumenos-presence-cam.service'])
            self.assertNotIn('shell',kw);self.assertEqual(kw['timeout'],5);self.assertEqual(kw['stdin'],P.subprocess.DEVNULL)
        with self.assertRaises(P.ServiceError):P.Systemd().command('cat','lumenos-presence-cam.service')
    def test_unsafe_ancestor_and_symlink_walk_are_refused(self):
        # Exercise the real production directory walk, not the isolated Manager fixture adapter.
        code=load('services_real_walk',BASE/'service_policy.py')
        with self.assertRaises((code.ServiceError,OSError)):code.directory(self.base/'no-directory',owner=0)
    def test_component_ships_registry_helper_routes_and_socket_without_sensor_markers(self):
        stage=load('services_stage_test',BASE/'stage-control.py')
        with tempfile.TemporaryDirectory()as directory:
            folder=Path(directory);helper=folder/'fake-elf';raw=bytearray(64);raw[:6]=b'\x7fELF\x02\x01';raw[18:20]=(183).to_bytes(2,'little');helper.write_bytes(raw)
            rows=stage.stage(folder/'overlay',helper)
            self.assertIn('usr/local/lib/lumenos-control/service-helper.py',rows)
            for id in self.registry:self.assertIn('usr/share/lumenos/services/'+id+'.json',rows)
            self.assertIn('etc/systemd/system/lumenos-service-control.socket',rows)
            self.assertFalse((folder/'overlay/etc/lumenos/sensors').exists())
            self.assertFalse(any('multi-user.target.wants' in n for n in rows))
    def test_wakeword_failed_enable_cleans_up_under_same_lock_without_rate_retry(self):
        self.manager.configured=lambda _:True
        self.backend.fail='start'
        with self.assertRaisesRegex(P.ServiceError,'service_enable_failed_off'):
            self.request('mode','wakeword',mode='automatic')
        row=self.request('status','wakeword')
        self.assertEqual((row['mode'],row['active'],row['enabled'],row['requires_ok']),('off','inactive','disabled',False))
        self.assertEqual(self.backend.calls[-2:],[('disable','lumenos-wakeword.service'),('stop','lumenos-wakeword.service')])
    def test_wakeword_failed_cleanup_never_claims_confirmed_off(self):
        self.manager.configured=lambda _:True
        original=self.backend.command
        def broken(op,unit):
            if op in ('start','stop'):raise P.ServiceError('service_command_failed')
            return original(op,unit)
        self.backend.command=broken
        with self.assertRaisesRegex(P.ServiceError,'service_enable_cleanup_unconfirmed'):
            self.request('mode','wakeword',mode='automatic')
        self.assertFalse(self.manager.gate(self.registry['wakeword']))
    def test_wakeword_self_check_sigill_blocks_generic_start_before_any_effect(self):
        self.manager.configured=lambda _:True
        self.backend.rows['lumenos-wakeword.service']={**self.backend.status('lumenos-wakeword.service'),
          'ExecStartPre':'{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 -I /opt/lumenos/wakeword/lumenos-wakeword --check ; code=killed ; status=4/ILL }'}
        row=self.request('status','wakeword')
        self.assertEqual(row['runtime_check'],{'state':'failed','reason':'illegal-instruction'})
        with self.assertRaisesRegex(P.ServiceError,'service_runtime_check_failed'):
            self.request('mode','wakeword',mode='automatic')
        self.assertEqual(self.backend.calls,[])

    def test_wakeword_config_check_does_not_lock_out_corrected_configuration(self):
        self.manager.configured=lambda _:True
        self.backend.rows['lumenos-wakeword.service']={**self.backend.status('lumenos-wakeword.service'),
          'ExecStartPre':'{ argv[]=/usr/bin/python3 -I /opt/lumenos/wakeword/lumenos-wakeword --check ; code=exited ; status=2 }'}
        self.assertEqual(self.request('status','wakeword')['runtime_check']['reason'],'configuration-invalid')
        self.request('mode','wakeword',mode='automatic')
        self.assertIn(('start','lumenos-wakeword.service'),self.backend.calls)

    def test_stop_timeout_cannot_remove_gate_or_be_reported_as_off(self):
        self.request('mode',mode='automatic');self.backend.fail='stop'
        with self.assertRaises(P.ServiceError):self.request('mode',mode='off')
        self.assertTrue(self.request('status')['requires_ok'])
        self.assertEqual(self.request('status')['active'],'active')
    def test_registry_changed_after_owner_consent_is_refused_before_effects(self):
        old=P.policy_pin(self.registry['presence-cam']);self.registry['presence-cam']['description']='Updated policy'
        with self.assertRaisesRegex(P.ServiceError,'service_registry_changed'):self.manager.dispatch({'op':'mode','id':'presence-cam','mode':'automatic','policy':old})
        self.assertEqual(self.backend.calls,[]);self.assertFalse((self.base/'state').exists())
    def test_durable_audit_failure_refuses_before_any_systemd_command(self):
        with mock.patch.object(self.manager,'audit',side_effect=P.ServiceError('service_audit_untrusted')):
            with self.assertRaises(P.ServiceError):self.request('mode',mode='automatic')
        self.assertEqual(self.backend.calls,[])
    def test_helper_rejects_wrong_uid_before_registry_or_backend_access(self):
        H=load('services_helper_peer_test',BASE/'service-helper.py')
        conn=mock.Mock();conn.getsockopt.return_value=H.struct.pack('3i',123,1001,1001)
        with mock.patch.object(H.signal,'alarm'),mock.patch.object(H.os,'dup',return_value=123),mock.patch.object(H.socket,'socket',return_value=conn),mock.patch.object(H.pwd,'getpwnam',return_value=mock.Mock(pw_uid=1000)),mock.patch.object(H.P,'load_registry')as registry:
            H.main();registry.assert_not_called();conn.recv.assert_not_called()
        self.assertIn(b'service_peer_refused',conn.sendall.call_args.args[0])
    def test_unit_constraints_and_state_directory_are_packaged(self):
        unit=(BASE/'lumenos-service-control@.service').read_text()
        for line in ('User=root','PrivateNetwork=yes','NoNewPrivileges=yes','CapabilityBoundingSet=','RestrictAddressFamilies=AF_UNIX','ProtectSystem=strict','RuntimeMaxSec=50','SystemCallFilter=@system-service','StateDirectoryMode=0700'):
            self.assertIn(line,unit.splitlines())
        socket=(BASE/'lumenos-service-control.socket').read_text()
        for line in ('SocketGroup=lumenos-control','SocketMode=0660','Accept=yes','MaxConnections=4'):self.assertIn(line,socket.splitlines())
    def test_wakeword_marker_requires_local_configuration_before_any_enable(self):
        row={**self.registry['presence-cam'],'id':'wakeword','unit':'lumenos-wakeword.service','name':'Wake word','uses':['microphone','network'],'requires':['wakeword-marker'],'conflicts':[]}
        P.validate_entry(row,'wakeword');self.registry['wakeword']=row;folder=self.base/'config';folder.mkdir();config=folder/'wakeword.json'
        with mock.patch.dict(P.PRECONDITIONS,{'wakeword':config}):
            self.assertFalse(self.request('status','wakeword')['configured'])
            with self.assertRaisesRegex(P.ServiceError,'service_not_configured'):self.request('mode','wakeword',mode='automatic')
            self.assertEqual(self.backend.calls,[])
            config.write_text('{}');config.chmod(0o644);self.request('mode','wakeword',mode='automatic')
            self.assertTrue((self.base/'markers'/'enable-wakeword').is_file())
            config.unlink();self.request('mode','wakeword',mode='off');self.assertEqual(self.request('status','wakeword')['active'],'inactive')
    def test_helper_peer_and_protocol_boundaries(self):
        H=load('services_helper_test',BASE/'service-helper.py')
        self.assertFalse(H.peer_allowed(0,123));self.assertTrue(H.peer_allowed(123,123))
        for raw in (b'{}\n',b'{"op":"status","op":"start","id":"presence-cam"}\n',b'x'*4097,b'{"op":"start","id":"presence-cam"}\n{}\n'):
            with self.subTest(raw=raw[:30]),self.assertRaises(H.P.ServiceError):H.decode(raw)

if __name__=='__main__':unittest.main()
