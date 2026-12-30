"""Fresh owner-site bootstrap with mocked network/TLS, no services/PAM/devices."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
from unittest.mock import patch
import unittest

BASE=Path(__file__).resolve().parents[1]/'services/lumenos-control/server'
def load():
    spec=importlib.util.spec_from_file_location('owner_bootstrap',BASE/'bootstrap.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

class Bootstrap(unittest.TestCase):
    def setUp(self):
        self.b=load();self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.etc=self.root/'etc';self.state=self.root/'state'
        self.etc.mkdir(mode=0o755);self.state.mkdir(mode=0o750)
        self.config=self.etc/'control.json';self.calls=[]
    def tls(self,out,host,ip):
        self.calls.append((host,ip));out.mkdir(mode=0o700)
        (out/'cert.pem').write_text('synthetic certificate');(out/'cert.pem').chmod(0o644)
        (out/'key.pem').write_text('synthetic private key');(out/'key.pem').chmod(0o600)
        return 'a'*64
    def run_bootstrap(self,**kw):
        return self.b.bootstrap(self.config,self.state,hostname='test-mirror',address=('192.168.2.3','192.168.2.0/24'),
            owner=os.getuid(),service_uid=os.getuid(),service_gid=os.getgid(),check_ancestors=False,
            make_tls=self.tls,verify_tls=lambda *a:'a'*64,**kw)
    def test_fresh_provision_then_replay_keeps_identity(self):
        result=self.run_bootstrap(ready=True,synchronized=True)
        cfg=json.loads(self.config.read_text());self.assertEqual(cfg['bind'],'192.168.2.3')
        self.assertEqual(cfg['origin'],'https://192.168.2.3:8443');self.assertEqual(cfg['networks'],['192.168.2.0/24'])
        self.assertEqual(result['certificate_sha256'],'a'*64);self.assertEqual(len(self.calls),1)
        self.assertEqual(self.config.stat().st_mode&0o777,0o644)
        result2=self.run_bootstrap(ready=True,synchronized=True)
        self.assertEqual(result,result2);self.assertEqual(len(self.calls),1)
        self.assertNotIn('password',json.dumps(result));self.assertNotIn('synthetic private key',json.dumps(result))
    def test_new_config_remains_readable_by_the_pre_a1_root(self):
        self.run_bootstrap(ready=True,synchronized=True)
        before=self.config.read_bytes();cfg=json.loads(before)
        spec=importlib.util.spec_from_file_location('pre_a1_config',BASE.parents[2]/'tests/fixtures/page-server-legacy/config_policy.py')
        legacy=importlib.util.module_from_spec(spec);spec.loader.exec_module(legacy)
        legacy.validate(cfg)
        self.assertEqual(cfg['kiosk_socket'],'/run/lumenos-control/kiosk.sock')
        # The old web proxy connects this same fixed default, with no new directory.
        self.b.C.validate(cfg)
        self.assertEqual(self.b.C.kiosk_socket(cfg['kiosk_socket']),'/run/lumenos-kiosk-proxy/kiosk.sock')
        self.assertEqual(self.config.read_bytes(),before)

    def test_waits_for_firstboot_clock_and_lan_before_writing(self):
        for ready,sync in ((False,False),(False,True),(True,False)):
            with self.subTest(ready=ready,sync=sync),self.assertRaises(ValueError):self.run_bootstrap(ready=ready,synchronized=sync)
            self.assertFalse(self.config.exists());self.assertEqual(self.calls,[])
    def test_existing_config_is_preserved_even_before_network_or_clock(self):
        self.run_bootstrap(ready=True,synchronized=True);before=self.config.read_bytes()
        self.run_bootstrap(ready=False,synchronized=False)
        self.assertEqual(before,self.config.read_bytes());self.assertEqual(len(self.calls),1)
    def test_invalid_or_symlinked_existing_config_refuses(self):
        target=self.root/'target';target.write_text('not json');self.config.symlink_to(target)
        with self.assertRaises((ValueError,OSError)):self.run_bootstrap(ready=True,synchronized=True)
        self.assertEqual(target.read_text(),'not json');self.assertEqual(self.calls,[])
    def test_publish_never_overwrites_a_concurrent_config(self):
        self.config.write_text('operator config');self.config.chmod(0o644)
        with self.assertRaises(FileExistsError):self.b.publish_once(self.config,b'new',os.getuid(),False)
        self.assertEqual(self.config.read_text(),'operator config')
    def test_interrupted_publish_hardlink_is_recovered(self):
        self.config.write_text('old');self.config.chmod(0o644);tmp=self.etc/'.control-bootstrap.pending';os.link(self.config,tmp)
        self.b.cleanup_pending(self.config,os.getuid(),False)
        self.assertFalse(tmp.exists());self.assertEqual(self.config.stat().st_nlink,1)
    def test_private_primary_address_selection(self):
        routes=[{'dst':'default','dev':'wlan0','metric':600}]
        addrs=[{'ifname':'wlan0','addr_info':[{'family':'inet','local':'192.168.2.3','prefixlen':24,'scope':'global'}]}]
        self.assertEqual(self.b.select_address(routes,addrs),('192.168.2.3','192.168.2.0/24'))
        addrs[0]['addr_info'][0]['local']='8.8.8.8'
        with self.assertRaises(ValueError):self.b.select_address(routes,addrs)
        routes.append({'dst':'default','dev':'eth0','metric':600})
        with self.assertRaises(ValueError):self.b.select_address(routes,addrs)
    def test_interrupted_tls_generation_is_retried_before_identity_publication(self):
        pending=self.state/'tls.pending';pending.mkdir(mode=0o700)
        (pending/'key.pem').write_text('partial');(pending/'key.pem').chmod(0o600)
        self.run_bootstrap(ready=True,synchronized=True)
        self.assertFalse(pending.exists());self.assertTrue((self.state/'tls/key.pem').is_file())
    def test_real_tls_bootstrap_and_replay_without_network_or_root(self):
        if not __import__('shutil').which('openssl'):self.skipTest('openssl required')
        result=self.b.bootstrap(self.config,self.state,hostname='x'*65+'.lan',address=('192.168.2.3','192.168.2.0/24'),
            owner=os.getuid(),service_uid=os.getuid(),service_gid=os.getgid(),check_ancestors=False,ready=True,synchronized=True)
        self.assertRegex(result['certificate_sha256'],r'^[a-f0-9]{64}$')
        again=self.b.bootstrap(self.config,self.state,hostname='test-mirror',address=None,
            owner=os.getuid(),service_uid=os.getuid(),service_gid=os.getgid(),check_ancestors=False,ready=False,synchronized=False)
        self.assertEqual(result,again)
    def test_info_replay_does_not_rewrite_flash(self):
        self.run_bootstrap(ready=True,synchronized=True)
        path=self.etc/'control-info.json';before=path.stat()
        self.run_bootstrap(ready=True,synchronized=True)
        self.assertEqual((before.st_ino,before.st_mtime_ns),(path.stat().st_ino,path.stat().st_mtime_ns))
    def test_pending_recovery_as_root_without_dac_override(self):
        prefix=['unshare','--map-root-user','--map-auto','setpriv',
                '--bounding-set=-all,+chown,+dac_read_search,+fowner']
        try:pre=subprocess.run(prefix+['true'],capture_output=True,timeout=10)
        except (OSError,subprocess.TimeoutExpired):self.skipTest('restricted mapped user namespace unavailable')
        if pre.returncode:self.skipTest('restricted mapped user namespace unavailable')
        script="""
import importlib.util,os,tempfile
from pathlib import Path
spec=importlib.util.spec_from_file_location('bootstrap',sys.argv[1]);b=importlib.util.module_from_spec(spec);spec.loader.exec_module(b)
with tempfile.TemporaryDirectory() as folder:
 state=Path(folder);pending=state/'tls.pending';pending.mkdir(mode=0o700)
 key=pending/'key.pem';key.write_text('partial');key.chmod(0o600)
 os.chown(key,1,1);os.chown(pending,1,1)
 try:
  b.recover_tls_pending(state,0,1)
  assert not pending.exists()
  effective=int(next(line.split()[1]for line in open('/proc/self/status')if line.startswith('CapEff:')),16)
  assert not effective&2, 'DAC_OVERRIDE must be absent'
  config_dir=state/'etc';config_dir.mkdir(mode=0o755);config=config_dir/'control.json'
  options=dict(hostname='test-mirror',address=('192.168.2.3','192.168.2.0/24'),ready=True,synchronized=True,
               owner=0,service_uid=1,service_gid=1,check_ancestors=False)
  def interrupted(*args):raise RuntimeError('simulated crash after service chown')
  try:b.bootstrap(config,state,verify_tls=interrupted,**options)
  except RuntimeError:pass
  else:raise AssertionError('crash was not injected')
  assert (state/'tls.pending').stat().st_uid==1
  result=b.bootstrap(config,state,**options)
  assert not (state/'tls.pending').exists()
  assert (state/'tls').stat().st_uid==1
  assert result==b.bootstrap(config,state,**options)
 finally:
  for parent,dirs,files in os.walk(state):
   for name in dirs:os.chown(Path(parent)/name,0,0)

"""
        result=subprocess.run(prefix+[sys.executable,'-c','import sys\n'+script,str(BASE/'bootstrap.py')],capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
    def test_fresh_start_request_runs_once_then_latches(self):
        status=self.root/'runtime/status.json';done=self.root/'runtime/done';status.parent.mkdir(mode=0o755)
        starts=[];stops=[]
        options=dict(config=self.config,state=self.state,status=status,done=done,hostname='test-mirror',owner=os.getuid(),service_uid=os.getuid(),service_gid=os.getgid(),check_ancestors=False,
                     address_reader=lambda:('192.168.2.3','192.168.2.0/24'),start=lambda:starts.append(True),stop_retry=lambda:stops.append(True))
        self.assertEqual(self.b.run_once(ready=False,synchronized=False,**options),0)
        self.assertEqual(json.loads(status.read_text())['state'],'waiting');self.assertEqual(starts,[]);self.assertFalse(done.exists())
        with patch.object(self.b,'make_tls',self.tls),patch.object(self.b,'verify_tls',lambda *a:'a'*64):
            self.assertEqual(self.b.run_once(ready=True,synchronized=True,**options),0)
        self.assertEqual(starts,[True]);self.assertEqual(stops,[True]);before=status.stat()
        self.assertEqual(self.b.run_once(ready=True,synchronized=True,**options),0)
        self.assertEqual(starts,[True]);self.assertEqual(before.st_mtime_ns,status.stat().st_mtime_ns)
    def test_existing_config_discovery_never_starts_an_operator_stopped_site(self):
        self.run_bootstrap(ready=True,synchronized=True)
        # Crash after publish's link but before its staging-name unlink.
        os.link(self.config,self.etc/'.control-bootstrap.pending')
        status=self.root/'runtime/status.json';done=self.root/'runtime/done';status.parent.mkdir(mode=0o755);starts=[]
        with patch.object(self.b,'verify_tls',side_effect=ValueError('SAN mismatch')):
            result=self.b.run_once(config=self.config,state=self.state,status=status,done=done,hostname='test-mirror',ready=False,synchronized=False,
                owner=os.getuid(),service_uid=os.getuid(),service_gid=os.getgid(),check_ancestors=False,address_reader=lambda:None,assigned_reader=lambda:{'192.168.2.8'},start=lambda:starts.append(True),stop_retry=lambda:None)
        self.assertEqual(result,0);self.assertEqual(starts,[]);self.assertTrue(done.exists())
        self.assertEqual(json.loads(status.read_text())['state'],'configured')
        self.assertIn('discovery_warning',json.loads(status.read_text()))
        self.assertIs(json.loads(status.read_text())['bind_present'],False)
        self.assertIn('DHCP reservation',json.loads(status.read_text())['reason'])
    def test_unpublished_certificate_for_an_old_ip_is_replaced(self):
        if not __import__('shutil').which('openssl'):self.skipTest('openssl required')
        tls=self.state/'tls';self.b.make_tls(tls,'test-mirror','192.168.2.9')
        result=self.b.bootstrap(self.config,self.state,hostname='mirror.home',address=('192.168.2.3','192.168.2.0/24'),owner=os.getuid(),
            service_uid=os.getuid(),service_gid=os.getgid(),check_ancestors=False,ready=True,synchronized=True)
        cfg=json.loads(self.config.read_text());self.assertEqual(self.b.verify_tls(cfg,os.getuid()),result['certificate_sha256'])
        cfg['origin']='https://192.168.2.9:8443'
        with self.assertRaises(subprocess.CalledProcessError):self.b.verify_tls(cfg,os.getuid())
    def test_tls_name_check_requires_exact_positive_output_even_with_zero_exit(self):
        if not __import__('shutil').which('openssl'):self.skipTest('openssl required')
        tls=self.state/'tls';self.b.make_tls(tls,'mirror.home','192.168.2.3')
        cfg={'cert':str(tls/'cert.pem'),'key':str(tls/'key.pem')}
        for host,label in (('192.168.2.3','IP'),('mirror.home','Hostname')):
            cfg['origin']='https://'+host+':8443'
            positive=f'{label} {host} does match certificate\n'
            for output in (f'{label} {host} does NOT match certificate\n', '',
                           'unrecognized output\n', positive+'unexpected extra line\n',
                           positive.replace(host,'wrong.example')):
                with self.subTest(host=host,output=output):
                    with patch.object(self.b.subprocess,'run',return_value=subprocess.CompletedProcess([],0,output)):
                        with self.assertRaises(subprocess.CalledProcessError):
                            self.b.verify_tls(cfg,os.getuid())
            with patch.object(self.b.subprocess,'run',return_value=subprocess.CompletedProcess([],0,positive)) as run:
                self.assertRegex(self.b.verify_tls(cfg,os.getuid()),r'^[a-f0-9]{64}$')
                self.assertEqual(run.call_args.kwargs['env']['LC_ALL'],'C')

    def test_missing_published_config_never_rotates_identity(self):
        self.run_bootstrap(ready=True,synchronized=True);before=(self.state/'tls/cert.pem').read_bytes();self.config.unlink()
        with self.assertRaises(ValueError):self.run_bootstrap(ready=True,synchronized=True)
        self.assertEqual((self.state/'tls/cert.pem').read_bytes(),before);self.assertEqual(len(self.calls),1)
    def test_unsuitable_firstboot_hostname_does_not_block_ip_endpoint(self):
        self.b.bootstrap(self.config,self.state,hostname='my_mirror',address=('192.168.2.3','192.168.2.0/24'),owner=os.getuid(),service_uid=os.getuid(),
            service_gid=os.getgid(),check_ancestors=False,ready=True,synchronized=True,make_tls=self.tls,verify_tls=lambda *a:'a'*64)
        self.assertEqual(self.calls[0][0],'lumenos-mirror')
    def test_address_selection_rejects_ambiguity_and_skips_unusable_addresses(self):
        routes=[{'dst':'default','dev':'eth0','metric':100},{'dst':'default','dev':'wlan0','metric':600}]
        addrs=[{'ifname':'eth0','addr_info':[{'family':'inet','local':'192.168.2.3','prefixlen':24,'scope':'global'}]},
               {'ifname':'wlan0','addr_info':[{'family':'inet','local':'192.168.3.3','prefixlen':24,'scope':'global'}]}]
        self.assertEqual(self.b.select_address(routes,addrs),('192.168.2.3','192.168.2.0/24'))
        for flag in ('tentative','deprecated'):
            addrs[0]['addr_info'][0][flag]=True
            with self.assertRaises(ValueError):self.b.select_address(routes,addrs)
            del addrs[0]['addr_info'][0][flag]
        addrs[0]['addr_info'].append({'family':'inet','local':'192.168.2.4','prefixlen':24,'scope':'global'})
        with self.assertRaises(ValueError):self.b.select_address(routes,addrs)
    def test_real_failures_replace_wait_status_and_exhaust_a_per_boot_budget(self):
        status=self.root/'runtime/status.json';done=self.root/'runtime/done';status.parent.mkdir(mode=0o755);starts=[];stops=[]
        options=dict(config=self.config,state=self.state,status=status,done=done,hostname='test-mirror',owner=os.getuid(),service_uid=os.getuid(),service_gid=os.getgid(),check_ancestors=False,
                     address_reader=lambda:('192.168.2.3','192.168.2.0/24'),start=lambda:starts.append(True),stop_retry=lambda:stops.append(True))
        for _ in range(8):self.assertEqual(self.b.attempt_once(ready=False,synchronized=False,**options),0)
        self.assertFalse((status.parent/'attempts.json').exists())
        with patch.object(self.b,'make_tls',side_effect=subprocess.CalledProcessError(1,['openssl','secret-should-not-leak'])) as make:
            for _ in range(self.b.MAX_ATTEMPTS+2):self.assertEqual(self.b.attempt_once(ready=True,synchronized=True,**options),0)
            self.assertEqual(make.call_count,self.b.MAX_ATTEMPTS)
        result=json.loads(status.read_text());self.assertEqual(result['state'],'failed')
        self.assertEqual(result['category'],'CalledProcessError');self.assertEqual(result['attempts'],self.b.MAX_ATTEMPTS)
        self.assertFalse(result['retrying']);self.assertNotIn('secret-should-not-leak',status.read_text())
        self.assertTrue(done.exists());self.assertEqual(starts,[]);self.assertEqual(stops,[True])
    def test_attempt_is_debited_before_a_process_can_die(self):
        status=self.root/'runtime/status.json';done=self.root/'runtime/done';status.parent.mkdir(mode=0o755)
        options=dict(config=self.config,state=self.state,status=status,done=done,hostname='test-mirror',owner=os.getuid(),service_uid=os.getuid(),service_gid=os.getgid(),check_ancestors=False,
                     address_reader=lambda:('192.168.2.3','192.168.2.0/24'),start=lambda:None,stop_retry=lambda:None,ready=True,synchronized=True)
        with patch.object(self.b,'make_tls',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):self.b.attempt_once(**options)
        self.assertEqual(json.loads((status.parent/'attempts.json').read_text())['attempts'],1)
    def test_hostname_fallback_checks_labels_and_openssl_cn_limit(self):
        tool=self.b.tls_tool()
        for name in ('a-.b','a.-b','x'*64,'x'*65+'.lan','my_mirror','mirror.','1.2.3.4','-mirror'):
            self.assertEqual(tool.hostname_for_tls(name),'lumenos-mirror',name)
        for name in ('mirror','mirror.home','a-b.home'):
            self.assertEqual(tool.hostname_for_tls(name),name)
    def test_unit_is_timer_started_and_does_not_gate_boot(self):
        timer=(BASE/'lumenos-control.timer').read_text();retry=(BASE/'lumenos-control-bootstrap.timer').read_text();unit=(BASE/'lumenos-control-bootstrap.service').read_text()
        self.assertIn('Unit=lumenos-control.service',timer);self.assertNotIn('OnUnitInactiveSec',timer)
        self.assertIn('Unit=lumenos-control-bootstrap.service',retry);self.assertIn('OnUnitInactiveSec=60',retry)
        self.assertNotIn('WantedBy=multi-user.target',unit);self.assertIn('PrivateDevices=yes',unit)
        self.assertNotIn('ExecStartPost',unit);self.assertIn('ConditionPathExists=!/run/lumenos-control-bootstrap/done',unit)
        stage=(BASE/'stage-control.py').read_text();self.assertIn("'bootstrap.py'",stage);self.assertIn("'provision-tls.py'",stage)

if __name__=='__main__':unittest.main()
