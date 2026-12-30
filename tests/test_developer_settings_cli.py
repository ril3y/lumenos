"""Root CLI settings adapters with synthetic root facts and a fake live A/B status socket."""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import stat
import types
import unittest
from unittest.mock import patch
import test_developer_store as F
from test_developer_loader import U

P,S=F.P,F.S
X=F.module('developer_settings')


class SettingsCli(unittest.TestCase):
    setUpClass=classmethod(F.DeveloperStore.setUpClass.__func__)
    setUp=F.DeveloperStore.setUp
    store=F.DeveloperStore.store
    desired=F.DeveloperStore.desired
    def setUp(self):
        F.DeveloperStore.setUp(self)
        self.storage=self.store();self.addCleanup(self.storage.close)
    def write(self,name,value,mode=0o600):
        path=self.root/name.lstrip('/')
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        parent=path.parent
        while parent!=self.root:parent.chmod(0o700);parent=parent.parent
        raw=value if isinstance(value,bytes)else json.dumps(value).encode()
        path.write_bytes(raw);path.chmod(mode);return path
    def abctl(self,value,boot=None,mode=0o600):
        """The root-only live status socket (lumenos-abctl-status): one fixed reply per connection.
        The helper sends nothing; the reply carries this boot's id unless `boot` overrides it."""
        import socket,threading
        self.write('/usr/share/lumenos/layout',b'ab-1\n',0o644)
        run=self.root/'run';run.mkdir(mode=0o755,exist_ok=True);run.chmod(0o755)
        path=run/'lumenos-abctl-status.sock'
        if hasattr(self,'server'):self.server.close()
        path.unlink(missing_ok=True)
        server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);server.bind(str(path));server.listen(4)
        os.chmod(path,mode);self.server=server;self.addCleanup(server.close)
        reply=value if isinstance(value,bytes) else json.dumps(
            value if not isinstance(value,dict) or 'boot_id' in value or boot is False
            else dict(value,boot_id=boot or U.boot_id())).encode()
        self.requests=[]
        def serve():
            while True:
                try:conn,_=server.accept()
                except OSError:return
                with conn:
                    conn.settimeout(5);got=b''
                    try:
                        while True:
                            chunk=conn.recv(4096)
                            if not chunk:break
                            got+=chunk
                    except OSError:pass
                    self.requests.append(got)
                    conn.sendall(reply)
        threading.Thread(target=serve,daemon=True).start()
        return path
    def test_live_trial_is_queried_not_inferred_from_old_receipt(self):
        block={'copy':0,'state':{'active':'a','trial':None,'tries_left':0,'seq':7}}
        self.abctl(block);U._settings_live_guard(P,self.storage)
        block['state'].update(trial='b',tries_left=3)
        self.abctl(block)
        with self.assertRaises(U.UpdateBusy):U._settings_live_guard(P,self.storage)
        # A receipt that still says no trial never overrides the live control block.
        self.write('/run/lumenos-os-update/layout.json',{'control':{'trial':None}},0o644)
        with self.assertRaises(U.UpdateBusy):U._settings_live_guard(P,self.storage)
    def test_queued_owner_job_and_ui_recovery_refuse_without_device_probe(self):
        self.write('/var/lib/lumenos-control-updates/job.json',{'boot':'synthetic','phase':'queued'})
        with patch.object(U,'boot_id',return_value='synthetic'):
            with self.assertRaises(U.UpdateBusy):U._settings_live_guard(P,self.storage)
        (self.root/'var/lib/lumenos-control-updates/job.json').unlink()
        self.write('/var/lib/lumenos-update/state.json',{'schema':1,'components':{'ui':{'pending':{'version':'1.0.0'}}}})
        with self.assertRaises(U.UpdateBusy):U._settings_live_guard(P,self.storage)
    def test_malformed_live_control_and_unsafe_checker_refuse(self):
        good={'copy':1,'state':{'active':'a','trial':None,'tries_left':0,'seq':1}}
        for bad in ({},dict(good,copy=True),dict(good,state=None),dict(good,state=good['state']|{'seq':True})):
            self.abctl(bad)
            with self.assertRaises(U.UpdateError):U._settings_live_guard(P,self.storage)
        for bad in (dict(good,boot_id='00000000-0000-0000-0000-000000000000'),
                    {'copy':1,'state':good['state']}|{'boot_id':None},b'',b'x'*5000):
            self.abctl(bad)
            with self.assertRaises(U.UpdateError):U._settings_live_guard(P,self.storage)
        self.abctl(good)
        U._settings_live_guard(P,self.storage)
        self.assertEqual(self.requests,[b''])                     # the helper sends no request
        self.abctl(good,mode=0o666)                               # a socket others could reach
        with self.assertRaises(U.UpdateError):U._settings_live_guard(P,self.storage)
        self.server.close();(self.root/'run/lumenos-abctl-status.sock').unlink()
        with self.assertRaisesRegex(U.UpdateError,'unavailable'):U._settings_live_guard(P,self.storage)
        self.write('/usr/share/lumenos/layout',b'unknown-layout\n',0o644)
        with self.assertRaises(U.UpdateError):U._settings_live_guard(P,self.storage)
    def test_invalidation_keeps_installed_identity_and_bad_versions_but_erases_old_offers(self):
        installed={'version':'1.0.0','notes':None,'origin':{'synthetic':True}}
        state={'schema':1,'components':{'ui':{'installed_release':installed,'bad_versions':['0.9.0'],
            'available':'1.1.0','available_release':{'version':'1.1.0'},'last_check':1},'other':{'untouched':True}}}
        self.write('/var/lib/lumenos-update/state.json',state)
        public=self.write('/var/lib/lumenos-update/status-ui.json',{'schema':1,'component':'ui','current':'1.0.0',
            'available':'1.1.0','phase':'available','known_bad':False},0o644)
        U._settings_invalidate(P,self.storage,('ui',))
        saved=json.loads((self.root/'var/lib/lumenos-update/state.json').read_bytes())
        row=saved['components']['ui']
        self.assertEqual(row['installed_release'],installed);self.assertEqual(row['bad_versions'],['0.9.0'])
        self.assertNotIn('available',row);self.assertEqual(saved['components']['other'],{'untouched':True})
        status=json.loads(public.read_bytes());self.assertEqual(status['phase'],'idle');self.assertIsNone(status['available'])
        self.assertEqual(status['current'],'1.0.0');self.assertEqual(stat.S_IMODE(public.stat().st_mode),0o644)
        with self.assertRaises(U.UpdateError):U._settings_invalidate(P,self.storage,('arbitrary',))
    def test_origin_shape_is_role_bound_and_does_not_accept_a_dev_version_as_stable(self):
        origin={'component':'ui','version':'1.1.0-dev.20261228.1','role':'developer','namespace':'lumenos-update-dev',
                'signer':P.public_key(self.key).fingerprint,'raw_sha256':'1'*64,'revision':7,
                'source_id':'2'*64,'policy_revision':3}
        self.assertEqual(U._settings_origin(P,origin,'ui'),origin)
        for key,value in (('role','stable'),('namespace','lumenos-os-update-dev'),('signer','x'),('revision',True),('source_id','bad')):
            bad=dict(origin);bad[key]=value
            with self.assertRaises((U.UpdateError,P.PolicyError)):U._settings_origin(P,bad,'ui')
    def test_cli_json_has_exact_fields_and_closes_custody_on_oversize(self):
        manager=X.Settings(P,self.storage,S,guard=lambda:None,invalidate=lambda names:None)
        closed=[];context=types.SimpleNamespace(store=types.SimpleNamespace(close=lambda:closed.append(True)))
        value={'expected_revision':0,'components':{'ui':{'auto_install':False,'install_hours':'02-05'},'os':{'auto_install':False,'install_hours':'02-05'}}}
        with patch.object(U,'_settings_manager',return_value=(manager,context)),patch.object(U.sys,'stdin',types.SimpleNamespace(buffer=io.BytesIO(json.dumps(value).encode()))):
            result=U._settings_command('settings-automatic')
        self.assertEqual(result['automatic']['revision'],1);self.assertEqual(closed,[True])
        with patch.object(U,'_settings_manager',return_value=(manager,context)),patch.object(U.sys,'stdin',types.SimpleNamespace(buffer=io.BytesIO(b'x'*32769))):
            with self.assertRaises(P.PolicyError):U._settings_command('settings-developer')
        self.assertEqual(closed,[True,True])
