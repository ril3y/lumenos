"""Offline packaging/helper compilation checks; no PAM/account/device actions."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'services/lumenos-control/server'
# The PAM helper gate is the owner-auth transport. CI sets LUMENOS_REQUIRE_TRANSPORT=1 and installs the
# build headers, so these never skip there; elsewhere they skip only when the headers are absent.
PAM_BUILD=bool(shutil.which('cc')and Path('/usr/include/security/pam_appl.h').exists())
if os.environ.get('LUMENOS_REQUIRE_TRANSPORT')=='1' and not PAM_BUILD:raise RuntimeError('LUMENOS_REQUIRE_TRANSPORT=1 needs cc and PAM headers (libpam0g-dev)')
def load(name):
    spec=importlib.util.spec_from_file_location(name,BASE/(name+'.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
class Stage(unittest.TestCase):
    def test_new_overlay_has_private_helper_contract_but_is_not_enabled(self):
        with tempfile.TemporaryDirectory()as d:
            d=Path(d);helper=d/'arm64';helper.write_bytes(b'\x7fELF\x02\x01'+bytes(12)+(183).to_bytes(2,'little')+bytes(100))
            rows=load('stage-control').stage(d/'overlay',helper)
            self.assertIn('etc/pam.d/lumenos-control',rows)
            self.assertIn('usr/local/lib/lumenos-control/setup_card.py',rows)
            self.assertIn('usr/local/lib/lumenos-control/face_sleep.py',rows)
            self.assertEqual((d/'overlay/usr/local/lib/lumenos-control/setup_card.py').read_bytes(),(BASE/'setup_card.py').read_bytes())
            self.assertEqual(rows['usr/local/libexec/lumenos-control-pam']['mode'],'0o755')
            self.assertFalse(any('.wants/'in x for x in rows))
            self.assertFalse(any('key.pem'in x or 'control.json'in x for x in rows))
            with self.assertRaises(FileExistsError):load('stage-control').stage(d/'overlay',helper)
            self.assertTrue((d/'overlay/control-component.json').exists())
            import json
            receipt=json.loads((d/'overlay/control-component.json').read_text())['files']
            lib='usr/local/lib/lumenos-control/site/'
            for font in [x for x in rows if x.endswith('.woff2')]:
                notice=font.replace('.woff2','-OFL.txt');self.assertIn(notice,rows);self.assertIn(notice,receipt)
            text=(d/'overlay'/lib/'manrope-OFL.txt').read_text()
            for required in ('Copyright 2018 The Manrope Project Authors','SIL OPEN FONT LICENSE Version 1.1','PERMISSION & CONDITIONS'):self.assertIn(required,text)
            # The root update helper pins the exact UI and A/B updater sources it may execute.
            import hashlib
            backend=json.loads((d/'overlay'/'usr/local/lib/lumenos-control/updates-backend.json').read_text())
            pin=lambda p:{'bytes':len(p.read_bytes()),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
            self.assertEqual(backend,{'schema':1,**pin(ROOT/'services/lumenos-update/lumenos-update'),'os':{'updater':pin(ROOT/'services/lumenos-ab/lumenos-os-update'),'abctl':pin(ROOT/'services/lumenos-ab/lumenos-abctl'),'delta':pin(ROOT/'services/lumenos-update/os_delta.py')}})
            for unit in ('lumenos-control-os-check.service','lumenos-control-os-install.service'):self.assertIn('etc/systemd/system/'+unit,rows)
            helper.write_bytes(b'not ARM64')
            with self.assertRaises(ValueError):load('stage-control').stage(d/'bad',helper)
            self.assertFalse((d/'bad').exists())
    @unittest.skipUnless(PAM_BUILD,'PAM build headers required')
    def test_helper_compiles_and_unprivileged_stdin_cannot_authenticate(self):
        with tempfile.TemporaryDirectory()as d:
            binary=Path(d)/'helper'
            subprocess.run(['cc','-Wall','-Wextra','-Werror','-O2',str(BASE/'pam-helper.c'),'-lpam','-o',str(binary)],check=True,capture_output=True)
            if os.geteuid()!=0:
                p=subprocess.run([str(binary)],input=b'Asynthetic-password\n',capture_output=True,timeout=2)
                self.assertNotEqual(p.returncode,0);self.assertEqual(p.stdout,b'')
    def test_locked_empty_expired_policy_and_no_pam_session_are_explicit(self):
        c=(BASE/'pam-helper.c').read_text()
        for required in ('SO_PEERCRED','pam_authenticate','pam_acct_mgmt','PAM_DISALLOW_NULL_AUTHTOK','PAM_USER','sp_pwdp','before_sp'):self.assertIn(required,c)
        for absent in ('pam_open_session','pam_chauthtok','system(', 'execl('):self.assertNotIn(absent,c)
    @unittest.skipUnless(PAM_BUILD,'PAM build headers required')
    def test_native_helper_gate_persists_backoff_and_excludes_parallel_auth(self):
        # Exercise the production C gate with synthetic time/files. No PAM calls.
        with tempfile.TemporaryDirectory()as folder:
            folder=Path(folder);driver=folder/'driver.c';binary=folder/'gate'
            driver.write_text('#define main original_helper_main\n#include "'+str(BASE/'pam-helper.c')+'"\n#undef main\n#include <assert.h>\n'+r'''
int main(int argc,char **argv){
    assert(argc==2);int fd=open(argv[1],O_RDWR|O_CREAT|O_EXCL,0600);assert(fd>=0);
    struct gate g;assert(gate_begin(fd,100,&g)==0);assert(gate_finish(fd,100,&g,0)==0);
    close(fd);
    fd=open(argv[1],O_RDWR);assert(gate_begin(fd,101,&g)==1);close(fd);
    fd=open(argv[1],O_RDWR);assert(gate_begin(fd,102,&g)==0);assert(g.failures==1);
    assert(gate_finish(fd,102,&g,0)==0);assert(g.next==106);close(fd);
    fd=open(argv[1],O_RDWR);assert(gate_begin(fd,106,&g)==0);assert(gate_finish(fd,106,&g,1)==0);assert(g.failures==0);assert(g.next==106);close(fd);
    uint64_t now=200;
    for(int i=0;i<8;i++){
        fd=open(argv[1],O_RDWR);assert(gate_begin(fd,now,&g)==0);assert(gate_finish(fd,now,&g,0)==0);assert(g.next>now&&g.next<=now+60);if(i>=5)assert(g.next==now+60);now=g.next;close(fd);
    }
    fd=open(argv[1],O_RDWR);assert(pwrite(fd,"broken",6,0)==6);assert(gate_begin(fd,999,&g)==-1);close(fd);
    return 0;
}
''')
            subprocess.run(['cc','-Wall','-Wextra','-Werror','-O2',str(driver),'-lpam','-o',str(binary)],check=True,capture_output=True)
            subprocess.run([str(binary),str(folder/'synthetic-attempts')],check=True,capture_output=True,timeout=5)
    def test_unit_sandbox_timer_and_installer_password_contract(self):
        unit=(BASE/'lumenos-control.service').read_text();helper=(BASE/'lumenos-control-auth@.service').read_text()
        self.assertIn('Group=lumenos-control',unit);self.assertNotIn('Group=mirror\n',unit)
        self.assertIn('Wants=network-online.target time-sync.target',unit)
        self.assertNotIn('WantedBy=multi-user.target',unit)
        self.assertIn('OnBootSec=15',(BASE/'lumenos-control.timer').read_text())
        for flag in ('SystemCallFilter=@system-service','RestrictNamespaces=yes','LockPersonality=yes','MemoryDenyWriteExecute=yes'):
            self.assertIn(flag,unit);self.assertIn(flag,helper)
        self.assertIn('CapabilityBoundingSet=CAP_DAC_READ_SEARCH CAP_AUDIT_WRITE',helper)
        self.assertIn('PrivateNetwork=yes',helper)
        import ast
        module=ast.parse((ROOT/'rootfs/overlay/usr/local/sbin/mirror-firstboot').read_text())
        apply=next(x for x in module.body if isinstance(x,ast.FunctionDef)and x.name=='apply_config')
        calls=[x for x in ast.walk(apply)if isinstance(x,ast.Call)and ast.unparse(x.func)=='subprocess.run']
        passwd=next(x for x in calls if isinstance(x.args[0],ast.List)and ast.literal_eval(x.args[0])==['chpasswd'])
        self.assertTrue(any(x.arg=='check'and ast.literal_eval(x.value)is True for x in passwd.keywords))
        self.assertIn("config['PASSWORD']",ast.unparse(passwd))
    @unittest.skipUnless(PAM_BUILD,'PAM build headers required')
    def test_root_permit_is_bound_and_priority_lane_still_throttles(self):
        with tempfile.TemporaryDirectory()as folder:
            folder=Path(folder);driver=folder/'priority.c';binary=folder/'priority'
            driver.write_text('#define main original_helper_main\n#include "'+str(BASE/'pam-helper.c')+'"\n#undef main\n#include <assert.h>\n'+r'''
int main(int argc,char **argv){
    assert(argc==2);int fd=open(argv[1],O_RDWR|O_CREAT|O_EXCL,0600);assert(fd>=0);
    uint64_t epoch[7]={1,2,3,4,5,6,7};unsigned char secret[32],bad[32]={0};
    assert(permit_issue(fd,100,epoch,secret)==0);assert(permit_valid(fd,101,epoch,secret));
    assert(!permit_valid(fd,101,epoch,bad));assert(!permit_valid(fd,86500,epoch,secret));
    epoch[3]++;assert(!permit_valid(fd,101,epoch,secret));epoch[3]--;
    char anon[1024],owner[1024];snprintf(anon,sizeof(anon),"%s-anon",argv[1]);snprintf(owner,sizeof(owner),"%s-owner",argv[1]);
    int a=open(anon,O_RDWR|O_CREAT|O_EXCL,0600),o=open(owner,O_RDWR|O_CREAT|O_EXCL,0600);struct gate g,h;
    assert(gate_begin(a,100,&g)==0);g.failures=6;assert(gate_finish(a,100,&g,0)==0);close(a);
    a=open(anon,O_RDWR);assert(gate_begin(a,101,&g)==1);
    assert(gate_begin(o,101,&h)==0);assert(gate_finish(o,101,&h,0)==0);close(o);
    o=open(owner,O_RDWR);assert(gate_begin(o,102,&h)==1);
    close(fd);close(a);close(o);return 0;
}
''')
            subprocess.run(['cc','-Wall','-Wextra','-Werror','-O2',str(driver),'-lpam','-o',str(binary)],check=True,capture_output=True)
            subprocess.run([str(binary),str(folder/'synthetic-permit')],check=True,capture_output=True,timeout=5)
    def test_image_activation_links_always_target_packaged_units(self):
        spec=importlib.util.spec_from_file_location('control_links',ROOT/'image/prepare-control.py');policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)
        stage=load('stage-control')
        for name,target in policy.LINKS.items():
            self.assertIn(Path(target).name,stage.UNITS)
            self.assertTrue((BASE/Path(target).name).is_file())
            self.assertNotIn('multi-user.target.wants',name)
        self.assertEqual(set(policy.LINKS),{'etc/systemd/system/timers.target.wants/lumenos-control-bootstrap.timer','etc/systemd/system/timers.target.wants/lumenos-control.timer','etc/systemd/system/sockets.target.wants/lumenos-control-auth.socket','etc/systemd/system/sockets.target.wants/lumenos-service-control.socket','etc/systemd/system/sockets.target.wants/lumenos-control-updates.socket','etc/systemd/system/sockets.target.wants/lumenos-control-privacy.socket','etc/systemd/system/sockets.target.wants/lumenos-control-camera.socket','etc/systemd/system/sockets.target.wants/lumenos-control-networks.socket','etc/systemd/system/sockets.target.wants/lumenos-control-ssh.socket','etc/systemd/system/sockets.target.wants/lumenos-control-voice.socket','etc/systemd/system/sockets.target.wants/lumenos-control-apps.socket','etc/systemd/system/sockets.target.wants/lumenos-apps-admission.socket'})
    @unittest.skipUnless(PAM_BUILD,'PAM build headers required')
    def test_native_lock_contention_waits_without_false_authentication_failure(self):
        with tempfile.TemporaryDirectory()as folder:
            folder=Path(folder);driver=folder/'locks.c';binary=folder/'locks'
            driver.write_text('#define main original_helper_main\n#include "'+str(BASE/'pam-helper.c')+'"\n#undef main\n#include <assert.h>\n#include <poll.h>\n#include <sys/wait.h>\n'+r'''
static void run(int fd,const char *name,int which,const uint64_t epoch[7],unsigned char secret[32]){
 int p[2];assert(pipe(p)==0);pid_t pid=fork();assert(pid>=0);
 if(pid==0){alarm(3);close(fd);close(p[0]);int other=open(name,O_RDWR);assert(other>=0);int rc;
  if(which==0){struct gate g;rc=gate_begin(other,100,&g);}
  else if(which==1)rc=permit_valid(other,100,epoch,secret)==1?0:1;
  else rc=permit_issue(other,100,epoch,secret);
  assert(write(p[1],"x",1)==1);close(other);_exit(rc==0?0:2);
 }
 close(p[1]);struct pollfd ready={p[0],POLLIN,0};assert(poll(&ready,1,100)==0);
 assert(flock(fd,LOCK_UN)==0);char c;assert(read(p[0],&c,1)==1);int status;assert(waitpid(pid,&status,0)==pid);
 assert(WIFEXITED(status)&&WEXITSTATUS(status)==0);close(p[0]);
}
int main(int argc,char **argv){
 alarm(4);assert(argc==2);int fd=open(argv[1],O_RDWR|O_CREAT|O_EXCL,0600);struct gate g;
 assert(gate_begin(fd,100,&g)==0);assert(gate_finish(fd,100,&g,1)==0);
 uint64_t epoch[7]={1,2,3,4,5,6,7};unsigned char secret[32];run(fd,argv[1],0,epoch,secret);close(fd);
 char name[1024];snprintf(name,sizeof(name),"%s-permit",argv[1]);fd=open(name,O_RDWR|O_CREAT|O_EXCL,0600);
 assert(permit_issue(fd,100,epoch,secret)==0);assert(flock(fd,LOCK_EX)==0);run(fd,name,1,epoch,secret);
 assert(flock(fd,LOCK_SH)==0);run(fd,name,2,epoch,secret);close(fd);return 0;
}
''')
            subprocess.run(['cc','-Wall','-Wextra','-Werror','-O2',str(driver),'-lpam','-o',str(binary)],check=True,capture_output=True)
            subprocess.run([str(binary),str(folder/'synthetic-locks')],check=True,capture_output=True,timeout=6)
