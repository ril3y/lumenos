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
from unittest.mock import patch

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

    def test_critical_wifi_refuses_but_optional_damage_is_isolated(self):
        for name in self.m.PRODUCT_FILES:
            with self.subTest(name=name):
                path=self.root/'firmware'/name;data=path.read_bytes()
                path.write_bytes(b'x'+data[1:])
                if name in self.m.CRITICAL_WIFI_FILES:
                    with self.assertRaises(RuntimeError): self.m.install_wifi_firmware()
                else:
                    self.m.install_wifi_firmware(); self.m.ensure_ssh_host_keys()
                    component='bluetooth' if name.endswith('.hcd') else 'audio'
                    with self.assertRaises(RuntimeError): self.m.verified_composition(component)
                path.write_bytes(data)
                path.rename(str(path)+'.held')
                if name in self.m.CRITICAL_WIFI_FILES:
                    with self.assertRaises(RuntimeError): self.m.install_wifi_firmware()
                else:
                    self.m.install_wifi_firmware()
                    with self.assertRaises(RuntimeError): self.m.verified_composition(component)
                Path(str(path)+'.held').rename(path)
        self.assertFalse(any('-A' in call for call in self.calls))

    def fresh_critical(self):
        # Actual dispatcher/config/Wi-Fi/SSH/commit/wipe path; only system effects
        # (mount, chpasswd, chown, sync, sshd) are faked. Disposable keys only.
        boot=self.root/'boot';boot.mkdir()
        self.m.BOOT_MNT=str(boot);self.m.DONE=str(self.root/'critical.done')
        self.m.PROV_BOOTID=str(self.root/'provisioned-boot-id')
        self.m.REBOOT_DONE=str(self.root/'reboot.done');self.m.boot_id=lambda:None
        self.m.HOME_MIRROR=str(self.root/'home/mirror')
        (self.root/'etc/hosts').write_text('127.0.0.1 localhost\n127.0.1.1 mirror\n')
        config=boot/self.m.CONFIG
        config.write_text('HOSTNAME=synthetic-mirror\nPASSWORD=synthetic-password\nWIFI_SSID=synthetic-network\nWIFI_PASSWORD=synthetic-passphrase\n#END\n')
        saved_run=self.m.run
        def effects(*args,**kwargs):
            if args[0] in ('mount','umount','chown'):
                self.calls.append(args);return ''
            return saved_run(*args,**kwargs)
        self.m.run=effects
        original=subprocess.run
        def process(args,*a,**kw):
            if list(args)[0] in ('sync','chpasswd'):
                self.calls.append((list(args)[0],));return subprocess.CompletedProcess(args,0,'','')
            return original(args,*a,**kw)
        with patch.object(self.m.subprocess,'run',process):
            self.assertEqual(self.m.critical_dispatch(),0)
        self.assertTrue(Path(self.m.DONE).exists())
        self.assertFalse(config.exists())
        wifi=self.root/'etc/NetworkManager/system-connections/mirror-wifi.nmconnection'
        self.assertIn('synthetic-network',wifi.read_text())
        self.assertIn('PasswordAuthentication yes',(self.root/'etc/ssh/sshd_config.d/20-mirror-firstboot.conf').read_text())
        self.assertIn(('sshd','-t'),self.calls)
        self.assertFalse(any('-A' in call for call in self.calls))

    def test_fresh_composed_network_and_ssh_complete_with_corrupt_optional_blobs(self):
        for name in self.m.OPTIONAL_FILES['audio']+self.m.OPTIONAL_FILES['bluetooth']:
            (self.root/'firmware'/name).write_bytes(b'corrupt optional payload')
        self.record['provenance']['audio_profile_sha256']='bad optional provenance'
        self.write()
        self.fresh_critical()
        with self.assertRaises(RuntimeError):self.m.verified_composition('audio')
        with self.assertRaises(RuntimeError):self.m.verified_composition('bluetooth')

    def test_unavailable_optional_components_do_not_prevent_fresh_network(self):
        self.record.update(schema=2,optional_components={'audio':{'state':'unavailable'},'bluetooth':{'state':'unavailable'}})
        for name in self.m.OPTIONAL_FILES['audio']+self.m.OPTIONAL_FILES['bluetooth']:
            (self.root/'firmware'/name).unlink();self.record['firmware'].pop(name)
        self.record['provenance']={'wireless_discovery_sha256':'d'*64}
        self.write();self.fresh_critical()
        self.m.optional_bt();self.m.optional_amp()
        self.assertTrue((self.root/'optional/bt').read_text().startswith('degraded'))
        self.assertTrue((self.root/'optional/amp').read_text().startswith('degraded'))

    def test_marker_and_identity_mutations_are_terminal(self):
        original=copy.deepcopy(self.record)
        for mutate in [lambda r:r.update(schema=3),lambda r:r.update(assembly_policy='developer-silent'),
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


class CompositionLayout(unittest.TestCase):
    """The receipt path follows the image's install layout, with no fallback between them."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='composition-layout-')
        self.addCleanup(self.temporary.cleanup)
        loader = importlib.machinery.SourceFileLoader('layout_firstboot', str(SCRIPT))
        self.m = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(self.m)
        self.layout = Path(self.temporary.name) / 'layout'

    def test_single_root_images_keep_the_receipt_in_usr_share(self):
        self.assertEqual(self.m.composition_path(str(self.layout)), '/usr/share/lumenos/host-composition.json')

    def test_ab_slots_read_it_from_persisted_var_lib(self):
        self.layout.write_text('ab-1\n')
        self.assertEqual(self.m.composition_path(str(self.layout)), '/var/lib/lumenos/host-composition.json')

    def test_an_unknown_layout_refuses_instead_of_guessing(self):
        self.layout.write_text('ab-9\n')
        self.assertIsNone(self.m.composition_path(str(self.layout)))
        self.m.COMPOSITION = None
        with self.assertRaisesRegex(RuntimeError, 'unknown install layout'):
            self.m.verified_composition('critical')
