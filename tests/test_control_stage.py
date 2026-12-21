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
def load(name):
    spec=importlib.util.spec_from_file_location(name,BASE/(name+'.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
class Stage(unittest.TestCase):
    def test_new_overlay_has_private_helper_contract_but_is_not_enabled(self):
        with tempfile.TemporaryDirectory()as d:
            d=Path(d);helper=d/'arm64';helper.write_bytes(b'\x7fELF\x02\x01'+bytes(12)+(183).to_bytes(2,'little')+bytes(100))
            rows=load('stage-control').stage(d/'overlay',helper)
            self.assertIn('etc/pam.d/lumenos-control',rows)
            self.assertEqual(rows['usr/local/libexec/lumenos-control-pam']['mode'],'0o755')
            self.assertFalse(any('.wants/'in x for x in rows))
            self.assertFalse(any('key.pem'in x or 'control.json'in x for x in rows))
            with self.assertRaises(FileExistsError):load('stage-control').stage(d/'overlay',helper)
            self.assertTrue((d/'overlay/control-component.json').exists())
            helper.write_bytes(b'not ARM64')
            with self.assertRaises(ValueError):load('stage-control').stage(d/'bad',helper)
            self.assertFalse((d/'bad').exists())
    @unittest.skipUnless(shutil.which('cc')and Path('/usr/include/security/pam_appl.h').exists(),'PAM build headers required')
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
