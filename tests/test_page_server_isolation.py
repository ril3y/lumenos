"""Host contracts for A1. No host users, units or fixed-port listeners are changed."""
import fcntl
import importlib.machinery
import importlib.util
import json
import http.client
from http.server import BaseHTTPRequestHandler
from threading import Thread
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
def load(name, rel):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / rel))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec); loader.exec_module(module)
    return module
W = load('isolated_web', 'services/lumenos-kiosk/lumenos-web')
M = load('isolated_media', 'services/lumenos-media/lumenos-media')
C = load('isolated_config', 'services/lumenos-control/server/config_policy.py')
D = load('isolated_derive', 'image/derive-from-parent.py')

class Listener(unittest.TestCase):
    def test_real_listener_has_fixed_production_owner_and_address_gate(self):
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0)); s.listen()
            W.validate_listener(s, owner=os.getuid(), address=s.getsockname())
            with self.assertRaises(ValueError): W.validate_listener(s)
            with self.assertRaises(ValueError): W.validate_listener(s, owner=os.getuid()+1, address=s.getsockname())
            with self.assertRaises(ValueError): W.validate_listener(s, owner=os.getuid(), address=('127.0.0.2',s.getsockname()[1]))
        with socket.socket() as s:
            s.bind(('127.0.0.1',0))
            with self.assertRaises(ValueError): W.validate_listener(s, owner=os.getuid(), address=s.getsockname())
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(('127.0.0.1',0))
            with self.assertRaises(ValueError): W.validate_listener(s, owner=os.getuid(), address=s.getsockname())
        with socket.socket(socket.AF_UNIX) as s:
            with self.assertRaises(ValueError): W.validate_listener(s, owner=os.getuid(), address=s.getsockname())

    def test_missing_or_ambiguous_activation_never_allocates_or_binds(self):
        valid={'LISTEN_PID':str(os.getpid()),'LISTEN_FDS':'1','LISTEN_FDNAMES':'lumenos-web'}
        for changes in ({'LISTEN_PID':'1'},{'LISTEN_FDS':'0'},{'LISTEN_FDS':'2'}, {'LISTEN_FDNAMES':'unknown'},{'LISTEN_FDNAMES':'lumenos-web:other'}):
            with patch.dict(os.environ,{**valid,**changes},clear=True), patch.object(W.socket,'socket') as create:
                with self.assertRaises(ValueError): W.activated_listener()
                create.assert_not_called()
        with patch.dict(os.environ,{},clear=True), patch.object(W.socket,'socket') as create:
            with self.assertRaises(ValueError): W.activated_listener()
            create.assert_not_called()

    def test_owned_cloexec_copy_and_no_exec_leak(self):
        # fd 3 is mutated only inside an owned subprocess, not the unittest runner.
        code=r'''
import importlib.machinery, importlib.util, os, socket, subprocess, sys
from unittest.mock import patch
l=importlib.machinery.SourceFileLoader('w',sys.argv[1]);s=importlib.util.spec_from_loader('w',l);w=importlib.util.module_from_spec(s);l.exec_module(w)
x=socket.socket();x.bind(('127.0.0.1',0));x.listen();address=x.getsockname()
if x.fileno()!=3: os.dup2(x.fileno(),3)
else: x.detach()
os.environ.update(LISTEN_PID=str(os.getpid()),LISTEN_FDS='1',LISTEN_FDNAMES='lumenos-web')
validate=w.validate_listener
with patch.object(w,'validate_listener',lambda s:validate(s,owner=os.getuid(),address=address)):
 y=w.activated_listener()
try: os.fstat(3);raise AssertionError('original survives')
except OSError: pass
assert not os.get_inheritable(y.fileno())
r=subprocess.run([sys.executable,'-I','-c','import os,sys;\ntry: os.fstat(int(sys.argv[1]))\nexcept OSError: sys.exit(0)\nsys.exit(1)',str(y.fileno())],close_fds=False)
assert r.returncode==0
y.close();x.close()
'''
        subprocess.run([sys.executable,'-I','-c',code,str(ROOT/'services/lumenos-kiosk/lumenos-web')],check=True,timeout=10)

    def test_server_adopts_instead_of_binding(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen()
            with patch.object(W.socket,'socket',side_effect=AssertionError('allocated new socket')):
                server=W.ActivatedHTTPServer(listener,object)
                self.assertIs(server.socket,listener)
                with self.assertRaises(RuntimeError):server.server_bind()
                with self.assertRaises(RuntimeError):server.server_activate()

    def test_retained_parent_listener_survives_two_server_instances(self):
        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200);self.end_headers();self.wfile.write(b'healthy')
            def log_message(self,*args):pass
        with socket.socket() as held:
            held.bind(('127.0.0.1',0));held.listen()
            address=held.getsockname()
            for _ in range(2):
                listener=socket.socket(fileno=fcntl.fcntl(held.fileno(),fcntl.F_DUPFD_CLOEXEC,3))
                server=W.ActivatedHTTPServer(listener,Health)
                thread=Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    conn=http.client.HTTPConnection(*address,timeout=2)
                    try:
                        conn.request('GET','/healthz');reply=conn.getresponse()
                        self.assertEqual((reply.status,reply.read()),(200,b'healthy'))
                    finally:conn.close()
                finally:server.shutdown();server.server_close();thread.join(2)
                self.assertEqual(held.getsockname(),address)

class Accounts(unittest.TestCase):
    def test_account_is_distinct_and_has_only_the_media_role(self):
        accounts={'lumenos-web':NS(pw_uid=910,pw_gid=910,pw_shell='/usr/sbin/nologin'),
                  'mirror':NS(pw_uid=1000,pw_gid=1000), 'lumenos-control':NS(pw_uid=920,pw_gid=920)}
        with patch.object(W.pwd,'getpwnam',accounts.__getitem__), patch.object(W.grp,'getgrnam',return_value=NS(gr_gid=930)), patch.object(W.os,'geteuid',return_value=910) as effective, patch.object(W.os,'getegid',return_value=910), patch.object(W.os,'getgroups',return_value=[910,930]) as groups:
            W.validate_account()
            for membership in ([910,1000],[910,920],[910,0],[910,44]):
                groups.return_value=membership
                with self.assertRaises(ValueError):W.validate_account()
            groups.return_value=[910,930]
            for uid in (0,1000,920):
                accounts['lumenos-web'].pw_uid=uid
                effective.return_value=uid
                with self.assertRaises(ValueError):W.validate_account()

    def test_only_exact_old_default_is_projected(self):
        self.assertEqual(C.kiosk_socket(C.LEGACY_KIOSK_SOCKET),C.KIOSK_SOCKET)
        self.assertEqual(C.kiosk_socket(C.KIOSK_SOCKET),C.KIOSK_SOCKET)
        for value in ('/run/other/kiosk.sock','/run/lumenos-control/../lumenos-control/kiosk.sock','',None):
            with self.assertRaises(ValueError):C.kiosk_socket(value)

    def test_projection_does_not_rewrite_persisted_config_or_mutate_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'control.json'
            path.write_bytes((ROOT/'services/lumenos-control/server/control.example.json').read_bytes())
            before=path.read_bytes();value=json.loads(before);snapshot=json.dumps(value,sort_keys=True)
            C.validate(value)
            self.assertEqual(C.kiosk_socket(value['kiosk_socket']),C.KIOSK_SOCKET)
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(json.dumps(value,sort_keys=True),snapshot)

    @unittest.skipUnless(shutil.which('systemd-sysusers'), 'host sysusers required for offline fixture')
    def test_sysusers_uses_only_synthetic_root_and_is_idempotent(self):
        # Account-file reflink on a busy btrfs host can stall in FICLONE. Keep
        # this owned synthetic fixture on tmpfs when available; no host /etc.
        memory_tmp='/dev/shm' if Path('/dev/shm').is_dir() and os.access('/dev/shm',os.W_OK) else None
        with tempfile.TemporaryDirectory(dir=memory_tmp) as tmp:
            root=Path(tmp);(root/'etc').mkdir();(root/'usr/lib/sysusers.d').mkdir(parents=True)
            (root/'etc/passwd').write_text('root:x:0:0:root:/root:/bin/sh\nmirror:x:1000:1000:Mirror:/home/mirror:/bin/bash\nlumenos-control:x:920:920:Control:/:/usr/sbin/nologin\n')
            (root/'etc/group').write_text('root:x:0:\nmirror:x:1000:\nlumenos-control:x:920:\n')
            shutil.copyfile(ROOT/'services/lumenos-kiosk/lumenos-web.conf',root/'usr/lib/sysusers.d/lumenos-web.conf')
            command=['systemd-sysusers','--root='+str(root),'lumenos-web.conf']
            subprocess.run(command,check=True,capture_output=True,timeout=10)
            before={name:(root/'etc'/name).read_bytes() for name in ('passwd','group')}
            subprocess.run(command,check=True,capture_output=True,timeout=10)
            self.assertEqual(before,{name:(root/'etc'/name).read_bytes() for name in before})
            rows={r.split(':')[0]:r.split(':') for r in before['passwd'].decode().splitlines()}
            self.assertNotIn(int(rows['lumenos-web'][2]),(0,1000,920))
            self.assertEqual(rows['lumenos-web'][-1],'/usr/sbin/nologin')
            self.assertNotIn('lumenos-web',before['group'].decode().split('mirror:x:1000:')[1].splitlines()[0])

class DeriveCompatibility(unittest.TestCase):
    def test_missing_parent_receipt_is_refused_before_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError,'full image build: parent control receipt'):
                D.validate_parent_control(Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()),[])


    def test_web_only_derivation_refuses_old_control_before_any_restaging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with self.assertRaisesRegex(ValueError,'full image build'):D.require_control_compatible(root)
            for name,source in D.CONTROL_COUPLED_SOURCES.items():
                target=root/name;target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes((ROOT/source).read_bytes())
            conf=root/'usr/lib/tmpfiles.d/lumenos-indicator.conf';conf.parent.mkdir(parents=True)
            conf.write_text('d /run/lumenos-kiosk-proxy 2750 lumenos-control lumenos-web -\n')
            D.require_control_compatible(root)
            for name in D.CONTROL_COUPLED_SOURCES:
                path=root/name;before=path.read_bytes();path.write_bytes(b'old source')
                with self.subTest(name=name),self.assertRaisesRegex(ValueError,'full image build'):D.require_control_compatible(root)
                path.write_bytes(before)
            conf.write_text('d /run/lumenos-control 0750 lumenos-control lumenos-control -\n')
            with self.assertRaisesRegex(ValueError,'full image build'):D.require_control_compatible(root)

class MediaRole(unittest.TestCase):
    def test_web_cannot_stop_or_alter_non_demo_run(self):
        manager=object.__new__(M.Manager);manager.stage=None;manager.asset='app_boo_sound'
        with patch.object(M,'web_uid',return_value=910), patch.object(manager,'stop') as stop, patch.object(manager,'start',return_value={}) as start, patch.object(manager,'status',return_value={}):
            for request in ({'op':'stop'},{'op':'start','request_id':'r','asset_id':'app_boo_sound'},
                            {'op':'start','request_id':'r','asset_id':'chime','lease_s':3},
                            {'op':'renew','expect_request_id':'r','expect_instance':'i','lease_s':3},
                            {'op':'overlay'}, {'op':'stage-start'}, {'op':[]}, {'op':'status','extra':1}):
                with self.assertRaises(M.Refused):manager.handle(request,910)
            stop.assert_not_called();start.assert_not_called()
            manager.asset='chime';manager.handle({'op':'stop'},910);stop.assert_called_once_with(None,None)
            manager.stage=object()
            with self.assertRaises(M.Refused):manager.handle({'op':'stop'},910)
            for asset in M.DEMO_ASSETS:manager.handle({'op':'start','request_id':'r','asset_id':asset},910)
            self.assertEqual(start.call_count,2)
            with self.assertRaises(M.Refused):manager.handle({'op':'status'},911)

class SourceContract(unittest.TestCase):
    def test_web_sandbox_groups_and_activation_limits_are_pinned(self):
        def properties(path):
            section=None;values={}
            for raw in (ROOT/path).read_text().splitlines():
                line=raw.strip()
                if not line or line.startswith('#'):continue
                if line.startswith('['):section=line[1:-1];continue
                key,value=line.split('=',1);values.setdefault((section,key),[]).append(value)
            return values
        web=properties('services/lumenos-kiosk/lumenos-web.service')
        self.assertEqual(web['Service','User'],['lumenos-web'])
        self.assertEqual(web['Service','Group'],['lumenos-web'])
        self.assertEqual(web['Service','SupplementaryGroups'],['lumenos-media-proxy'])
        self.assertEqual(web['Service','NoNewPrivileges'],['yes'])
        self.assertEqual(web['Service','ProtectSystem'],['strict'])
        self.assertEqual(web['Unit','StartLimitIntervalSec'],['0'])
        listener=properties('services/lumenos-kiosk/lumenos-web.socket')
        self.assertEqual(listener['Socket','TriggerLimitBurst'],['0'])


    def test_unit_and_builder_boundaries(self):
        read=lambda p:(ROOT/p).read_text()
        unit=read('services/lumenos-kiosk/lumenos-web.service')
        for item in ('User=lumenos-web','Group=lumenos-web','SupplementaryGroups=lumenos-media-proxy','Requires=lumenos-web.socket lumenos-page-accounts.service systemd-tmpfiles-setup.service'):
            self.assertIn(item,unit)
        sock=read('services/lumenos-kiosk/lumenos-web.socket')
        for item in ('ListenStream=127.0.0.1:8080','Accept=no','FileDescriptorName=lumenos-web','WantedBy=sockets.target'):
            self.assertIn(item,sock)
        for item in ('PartOf=','BindsTo=','SocketUser=','User='):self.assertNotIn(item,sock)
        control=read('services/lumenos-control/server/lumenos-control.service')
        self.assertIn('ReadWritePaths=-/run/lumenos-indicator /run/lumenos-kiosk-proxy',control)
        self.assertIn('RuntimeDirectoryMode=0750',control)
        source=read('services/lumenos-control/server/runtime.py')
        self.assertIn('create_kiosk_app(control,uid=page.pw_uid)',source)
        self.assertIn('start_indicator(control,mirror)',source)
        self.assertIn('stat.S_IMODE(parent.st_mode)==0o2750',source)
        stage=read('services/lumenos-control/server/stage-control.py')
        self.assertIn('d /run/lumenos-kiosk-proxy 2750 lumenos-control lumenos-web -',stage)
        self.assertNotIn('m lumenos-web lumenos-control',stage)
        self.assertIn('m mirror lumenos-control',stage) # retained for pre-A1 rollback roots only
        self.assertIn('lumenos-web.socket',read('image/build-image.sh'))
        self.assertIn('/usr/lib/sysusers.d/lumenos-web.conf',read('image/build-image.sh'))
        self.assertIn("('sockets.target', 'lumenos-web.socket')",read('image/derive-from-parent.py'))
        self.assertIn("'--root=' + str(Path(root).resolve())",read('image/derive-from-parent.py'))
        self.assertIn('Requires=lumenos-page-accounts.service',read('rootfs/overlay/etc/systemd/system/mirror-firstboot.service'))
        accounts=read('services/lumenos-kiosk/lumenos-page-accounts.service')
        self.assertNotIn('ConditionNeedsUpdate=',accounts)
        self.assertIn('ExecStart=/usr/bin/systemd-sysusers /usr/lib/sysusers.d/lumenos-control.conf /usr/lib/sysusers.d/lumenos-web.conf',accounts)
        self.assertIn('Before=systemd-tmpfiles-setup.service mirror-firstboot.service',accounts)
        self.assertIn('ReadWritePaths=/etc',accounts)
        self.assertIn('CapabilityBoundingSet=CAP_CHOWN CAP_DAC_OVERRIDE CAP_FOWNER',accounts)
        self.assertIn('SystemCallFilter=@system-service',accounts)
        media=read('services/lumenos-media/lumenos-media.service')
        self.assertIn('Group=lumenos-media-proxy',media)
        self.assertIn('SupplementaryGroups=mirror video render audio',media)
        self.assertIn('SupplementaryGroups=lumenos-media-proxy',read('services/lumenos-control/server/lumenos-control-apps@.service'))
        self.assertNotIn('SupplementaryGroups=mirror',unit)
        old_firstboot=read('tests/fixtures/page-server-legacy/mirror-firstboot.service')
        self.assertNotIn('lumenos-page-accounts',old_firstboot)
        self.assertNotIn('lumenos-web.socket',old_firstboot)
        # New enable links are Wants, not edits to any old-root firstboot guard.
        self.assertIn('WantedBy=sysinit.target',accounts)
        self.assertIn('WantedBy=sockets.target',sock)

if __name__=='__main__':unittest.main()
