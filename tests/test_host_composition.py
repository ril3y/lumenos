#!/usr/bin/env python3
"""Ordinary-file runtime receipt checks; fixture UID substitutes root ownership.

Disposable generated keys only. No device, mount, network, systemd or target code.
"""
import base64
import copy
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'rootfs/overlay/usr/local/sbin/mirror-firstboot'


class Composition(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='composed-host-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        loader = importlib.machinery.SourceFileLoader('composed_firstboot', str(SCRIPT))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        self.m = importlib.util.module_from_spec(spec)
        loader.exec_module(self.m)
        self.m.COMPOSITION = str(self.root/'host-composition.json')
        self.m.COMPOSITION_OWNER = os.geteuid()  # private ordinary-file ownership model
        self.m.FIRMWARE_DIR = str(self.root/'firmware')
        self.m.ETC = str(self.root/'etc')
        self.m.OPT_DIR = str(self.root/'optional')
        key = self.root/'etc/ssh/ssh_host_ed25519_key'
        key.parent.mkdir(parents=True)
        subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-C','disposable-test','-f',str(key)],check=True)
        public = ' '.join(key.with_suffix('.pub').read_text().split()[:2])
        wire = base64.b64decode(public.split()[1])
        self.record = {'schema':1,'kind':'lemonshatter-public-composition','assembly_policy':'product-required','assembly_id':'a'*32,
                       'release_sha256':'b'*64,'source_user':{'bytes':8192,'sha256':'c'*64},
                       'provenance':{n:'d'*64 for n in ['audio_profile_sha256','audio_toolset_sha256','audio_discovery_sha256','wireless_discovery_sha256']},
                       'ssh_client_publicfp':'SHA256:'+'A'*43,
                       'firmware':{},'ssh_host':{'algorithm':'ssh-ed25519','public_key':public,
                       'fingerprint':'SHA256:'+base64.b64encode(hashlib.sha256(wire).digest()).rstrip(b'=').decode(),
                       'readbacks':{}}}
        for i,name in enumerate(self.m.PRODUCT_FILES):
            path=self.root/'firmware'/name;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(bytes([i+1])*3262);path.chmod(0o644)
            self.record['firmware'][name]=self.receipt(path)
        for path,mode in [(key,0o600),(key.with_suffix('.pub'),0o644)]:
            path.chmod(mode)
            self.record['ssh_host']['readbacks']['/etc/ssh/'+path.name]={**self.receipt(path),'mode':format(mode,'04o'),'uid':0,'gid':0}
        self.write()
        self.real_run = self.m.run
        self.calls=[]
        def checked_run(*args,**kwargs):
            self.calls.append(args)
            if args[0]=='ssh-keygen':
                return self.real_run('/usr/bin/ssh-keygen',*args[1:],**kwargs)
            if args==('sshd','-t'):return ''
            raise AssertionError('unexpected command')
        self.m.run=checked_run
        self.m.ensure_privsep_dir=lambda:None
        self.m._with_vendor_mount=lambda *_:self.fail('legacy extraction invoked')

    @staticmethod
    def receipt(path):
        data=path.read_bytes();return {'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}

    def write(self):
        path=Path(self.m.COMPOSITION);path.write_text(json.dumps(self.record));path.chmod(0o644)

    def test_verified_product_preserves_all_firmware_and_host_key(self):
        before={p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(self.m.verified_composition()['assembly_id'],'a'*32)
        self.m.install_wifi_firmware();self.m.install_bt_firmware();self.m.ensure_ssh_host_keys()
        self.m.optional_bt();self.m.optional_amp()
        self.assertFalse(any('-A' in call for call in self.calls))
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.assertTrue((self.root/'optional/amp').read_text().startswith('done: host-composed'))

    def test_every_missing_or_changed_role_refuses_without_extraction_or_keygen_A(self):
        for name in self.m.PRODUCT_FILES:
            with self.subTest(name=name):
                path=self.root/'firmware'/name;data=path.read_bytes()
                path.write_bytes(b'x'+data[1:])
                with self.assertRaisesRegex(RuntimeError,'preserving files'):
                    self.m.install_wifi_firmware()
                path.write_bytes(data)
                path.rename(str(path)+'.held')
                with self.assertRaises(RuntimeError):self.m.install_bt_firmware()
                Path(str(path)+'.held').rename(path)
        self.assertEqual(self.calls,[])

    def test_marker_and_identity_mutations_are_terminal(self):
        original=copy.deepcopy(self.record)
        for mutate in [lambda r:r.update(schema=2),lambda r:r.update(assembly_policy='developer-silent'),
                       lambda r:r.update(assembly_id='../bad'),lambda r:r['firmware'].pop(self.m.PRODUCT_FILES[0]),
                       lambda r:r['ssh_host'].update(fingerprint='SHA256:'+'A'*43),
                       lambda r:r['ssh_host'].update(public_key='ssh-ed25519 !!!!'),
                       lambda r:r['ssh_host']['readbacks'].pop('/etc/ssh/ssh_host_ed25519_key'),
                       lambda r:r['ssh_host']['readbacks']['/etc/ssh/ssh_host_ed25519_key'].update(mode='0644')]:
            self.record=copy.deepcopy(original);mutate(self.record);self.write()
            with self.assertRaises(RuntimeError):self.m.ensure_ssh_host_keys()
        self.assertEqual(self.calls,[])

    def test_symlink_hardlink_permissions_owner_and_duplicate_json_refuse(self):
        path=self.root/'firmware'/self.m.PRODUCT_FILES[0]
        data=path.read_bytes();path.unlink();held=self.root/'held';held.write_bytes(data);held.chmod(0o644)
        path.symlink_to(held)
        with self.assertRaises(RuntimeError):self.m.verified_composition()
        path.unlink();os.link(held,path)
        with self.assertRaises(RuntimeError):self.m.verified_composition()
        path.unlink();path.write_bytes(data);path.chmod(0o666)
        with self.assertRaises(RuntimeError):self.m.verified_composition()
        path.chmod(0o644);self.m.COMPOSITION_OWNER+=1
        with self.assertRaises(RuntimeError):self.m.verified_composition()
        self.m.COMPOSITION_OWNER-=1
        Path(self.m.COMPOSITION).write_text('{"schema":1,"schema":1}')
        with self.assertRaises(RuntimeError):self.m.verified_composition()

    def test_key_failure_never_regenerates_and_absence_is_explicit_legacy(self):
        self.m.run=lambda *_args,**_kwargs: (_ for _ in ()).throw(RuntimeError('injected public derivation failure'))
        with self.assertRaises(RuntimeError):self.m.ensure_ssh_host_keys()
        Path(self.m.COMPOSITION).unlink()
        self.assertIsNone(self.m.verified_composition())


if __name__=='__main__':unittest.main()
