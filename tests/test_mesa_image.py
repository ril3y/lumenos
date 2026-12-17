"""Mesa data install, profile selection and process-map fixtures; no target code."""
import copy
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import lzma
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

REPO=Path(__file__).resolve().parents[1]
def load(name,path):
    loader=importlib.machinery.SourceFileLoader(name,str(REPO/path))
    spec=importlib.util.spec_from_loader(name,loader)
    m=importlib.util.module_from_spec(spec);loader.exec_module(m);return m
PREP=load('mesa_prepare','image/prepare-mesa.py')
PROFILE=load('graphics_profile','rootfs/overlay/usr/local/sbin/lumenos-graphics-profile')
GATE=load('graphics_gate','rootfs/overlay/usr/local/sbin/mirror-compositor')
UI=load('graphics_ui','rootfs/overlay/usr/local/sbin/lumenos-ui-launch')
FALLBACK=load('graphics_fallback','rootfs/overlay/usr/local/sbin/lumenos-graphics-fallback')


def fixture(extra=None):
    elf=bytearray(64);elf[:6]=b'\x7fELF\x02\x01';struct.pack_into('<HH',elf,16,3,183)
    files={n:bytes(elf)for n in PREP.LIBRARIES}
    files.update({'share/glvnd/egl_vendor.d/50_mesa.json':b'{"ICD":{"library_path":"libEGL_mesa.so.0"}}',
                  'share/drirc.d/00-mesa-defaults.conf':b'<driconf/>',
                  'review/never-execute.sh':b'exit 77\n'})
    links={'lib/libEGL_mesa.so.0':'libEGL_mesa.so.0.0.0','lib/libgbm.so.1':'libgbm.so.1.0.0'}
    if extra:files.update(extra)
    prefix='home/mirror/mesa-candidates/'+PREP.ID
    stream=io.BytesIO()
    with tarfile.open(fileobj=stream,mode='w:')as tar:
        for n,d in files.items():
            m=tarfile.TarInfo(prefix+'/'+n);m.size=len(d);m.mode=0o644;tar.addfile(m,io.BytesIO(d))
        for n,target in links.items():
            m=tarfile.TarInfo(prefix+'/'+n);m.type=tarfile.SYMTYPE;m.linkname=target;tar.addfile(m)
    body=lzma.compress(stream.getvalue())
    lock=json.loads((REPO/'build/locks/mesa.json').read_text())
    lock.update(archive_bytes=len(body),archive_sha256=PREP.sha(body),license_files={})
    return body,lock


class MesaImage(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def install(self):
        body,lock=fixture()
        # Synthetic payloads do not pretend to have the real artifact digest.
        with patch.object(PREP,'check_lock'):
            receipt=PREP.install(self.root,lock,body)
        # Runtime tests bind the fake tree to a trusted fixture, not to the real archive.
        receipt['archive_sha256']='71de3e04dac44500128e1d004bad4f394394c05b18548c71cd9fe9ca5d0ae8ee'
        prefix=self.root/PREP.PREFIX.lstrip('/')
        (prefix/'component.json').write_text(json.dumps(receipt))
        config=self.root/'etc/lumenos/graphics-profile';config.parent.mkdir(parents=True,mode=0o755)
        config.parent.parent.chmod(0o755)
        config.write_text(PREP.ID+'\n');config.chmod(0o644)
        return prefix,config

    def test_real_pin_rejects_changed_identity_and_missing_publication(self):
        lock=json.loads((REPO/'build/locks/mesa.json').read_text())
        PREP.check_lock(lock)
        with patch.object(PREP.urllib.request,'urlopen')as fetch,self.assertRaisesRegex(ValueError,'not published'):
            PREP.source_bytes(lock)
        fetch.assert_not_called()
        lock['archive_sha256']='0'*64
        with self.assertRaises(ValueError):PREP.check_lock(lock)

    def test_producer_license_and_qualification_mutations_refuse(self):
        approved=json.loads((REPO/'build/locks/mesa.json').read_text())
        for key,value in (('source_sha256','0'*64),('extra_commit','0'*40),
                          ('patch_sha256','0'*64),('version','26.3.99'),
                          ('license_files',{}),('qualification',{'relocated_prefix':'PASS'})):
            bad=copy.deepcopy(approved);bad[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):PREP.check_lock(bad)
        bad=copy.deepcopy(approved);bad['license_files']['license.rst']['sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'license'):PREP.check_lock(bad)

    def test_bad_archive_refused_before_unpack(self):
        lock=json.loads((REPO/'build/locks/mesa.json').read_text());p=self.root/'bad';p.write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'SHA256'):PREP.source_bytes(lock,p)

    def test_cli_default_verifies_committed_archive_from_another_directory(self):
        env=dict(os.environ);env.pop('LUMENOS_MESA_ARCHIVE',None)
        run=subprocess.run([sys.executable,'-I',str(REPO/'image/prepare-mesa.py'),'--verify-only'],
                           cwd=self.root,env=env,capture_output=True,text=True,timeout=15)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertIn('PASS pinned Mesa data artifact',run.stdout)

    def test_fifo_directory_and_symlink_sources_refuse_without_blocking(self):
        fifo=self.root/'fifo';os.mkfifo(fifo)
        regular=self.root/'regular';regular.write_bytes(b'x')
        link=self.root/'link';link.symlink_to(regular)
        for path in (fifo,self.root,link):
            with self.subTest(path=path):
                run=subprocess.run([sys.executable,'-I',str(REPO/'image/prepare-mesa.py'),
                    '--archive',str(path),'--verify-only'],capture_output=True,text=True,timeout=2)
                self.assertNotEqual(run.returncode,0)
                self.assertIn('REFUSED:',run.stderr)

    def test_umask002_does_not_leave_group_writable_intermediate_directories(self):
        previous=os.umask(0o002)
        try:prefix,config=self.install()
        finally:os.umask(previous)
        for path in prefix.rglob('*'):
            if path.is_dir() and not path.is_symlink():
                self.assertEqual(path.stat().st_mode&0o777,0o755,str(path))
        self.assertEqual(len(PROFILE.profile(config,prefix,os.geteuid(),self.root)['mappings']),4)

    def test_unpack_aarch64_and_paths(self):
        body,lock=fixture();files,links=PREP.unpack(body,lock['archive_prefix'])
        self.assertEqual(set(PREP.LIBRARIES)&set(files),set(PREP.LIBRARIES))
        for bad in ('../escape','/escape','lib/../../escape','lib\\bad'):
            body,lock=fixture({bad:b'x'})
            with self.subTest(bad=bad),self.assertRaises(ValueError):PREP.unpack(body,lock['archive_prefix'])

    def test_wrong_architecture_refused(self):
        body,lock=fixture({PREP.LIBRARIES[0]:b'\x7fELF'+bytes(64)})
        with self.assertRaisesRegex(ValueError,'AArch64'):PREP.unpack(body,lock['archive_prefix'])

    def test_data_only_install_preserves_system_libraries_and_refuses_replacement(self):
        system=self.root/'usr/lib';system.mkdir(parents=True);(system/'keep').write_bytes(b'stock')
        prefix,config=self.install()
        self.assertEqual((system/'keep').read_bytes(),b'stock')
        self.assertEqual((prefix/'review/never-execute.sh').stat().st_mode&0o777,0o644)
        body,lock=fixture()
        with patch.object(PREP,'check_lock'),self.assertRaisesRegex(ValueError,'exists'):
            PREP.install(self.root,lock,body)

    def test_explicit_stock_has_no_candidate_environment_and_unknown_refuses(self):
        config=self.root/'config';config.write_text('stock\n');config.chmod(0o644)
        self.assertEqual(PROFILE.profile(config,owner=os.geteuid(),boundary=self.root)['environment'],{})
        config.write_text('llvmpipe\n')
        with self.assertRaisesRegex(ValueError,'unknown'):PROFILE.profile(config,owner=os.geteuid(),boundary=self.root)

    def test_candidate_hashes_and_symlinks_verified_before_environment(self):
        prefix,config=self.install()
        result=PROFILE.profile(config,prefix,os.geteuid(),self.root)
        self.assertEqual(len(result['mappings']),4)
        self.assertEqual(result['environment']['LD_LIBRARY_PATH'],str(prefix/'lib'))
        (prefix/PREP.LIBRARIES[0]).write_bytes(b'tamper')
        with self.assertRaisesRegex(ValueError,'changed'):PROFILE.profile(config,prefix,os.geteuid(),self.root)

    def test_fallback_record_selects_stock_only_for_the_named_candidate(self):
        prefix,config=self.install()
        marker=self.root/'fallback.json'
        self.assertEqual(PROFILE.profile(config,prefix,os.geteuid(),self.root,marker)['id'],PROFILE.ID)
        marker.write_text(json.dumps({'from':PROFILE.ID}))
        result=PROFILE.profile(config,prefix,os.geteuid(),self.root,marker)
        self.assertEqual((result['id'],result['environment'],result['fallback_from']),('stock',{},PROFILE.ID))
        marker.write_text(json.dumps({'from':'mesa-27.0.0-other'}))
        self.assertEqual(PROFILE.profile(config,prefix,os.geteuid(),self.root,marker)['id'],PROFILE.ID)
        marker.unlink();marker.mkdir()
        self.assertEqual(PROFILE.profile(config,prefix,os.geteuid(),self.root,marker)['id'],'stock')

    def test_fallback_runs_once_per_candidate_and_never_loops(self):
        config=self.root/'graphics-profile';marker=self.root/'state/fallback.json';status=self.root/'status.json'
        calls=[];control=lambda *a:calls.append(a)
        config.write_text('stock\n')
        self.assertEqual(FALLBACK.run(config,marker,status,control),'stock-configured')
        self.assertEqual(calls,[]);self.assertFalse(marker.exists())
        config.write_text(PROFILE.ID+'\n')
        status.write_text(json.dumps({'graphics_profile':PROFILE.ID,'error':'renderer/session readiness timed out'}))
        self.assertEqual(FALLBACK.run(config,marker,status,control,clock=lambda:1),'fell-back')
        record=json.loads(marker.read_text())
        self.assertEqual((record['from'],record['to'],record['reason']),(PROFILE.ID,'stock','renderer/session readiness timed out'))
        self.assertEqual(calls,[('reset-failed','lumenos-compositor.service'),
                                ('start','--no-block','lumenos-compositor.service','lumenos-kiosk.service')])
        calls.clear()
        status.write_text(json.dumps({'graphics_profile':'stock','error':'stock failed too'}))
        self.assertEqual(FALLBACK.run(config,marker,status,control),'already-fallen-back')
        self.assertEqual(calls,[])

    def test_fallback_ignores_a_failure_on_a_different_profile(self):
        config=self.root/'graphics-profile';marker=self.root/'fallback.json';status=self.root/'status.json'
        config.write_text(PROFILE.ID+'\n');status.write_text(json.dumps({'graphics_profile':'stock'}))
        calls=[]
        self.assertEqual(FALLBACK.run(config,marker,status,lambda *a:calls.append(a)),'failure-was-not-the-candidate')
        self.assertEqual(calls,[]);self.assertFalse(marker.exists())

    def test_compositor_unit_wires_the_fallback_and_image_defaults_to_candidate(self):
        unit=(REPO/'rootfs/overlay/etc/systemd/system/lumenos-compositor.service').read_text().splitlines()
        self.assertIn('OnFailure=lumenos-graphics-fallback.service',unit)
        self.assertEqual((REPO/'rootfs/overlay/etc/lumenos/graphics-profile').read_text().strip(),PROFILE.ID)

    def test_writable_or_symlink_profile_refused(self):
        config=self.root/'config';config.write_text('stock');config.chmod(0o666)
        with self.assertRaises(ValueError):PROFILE.profile(config,owner=os.geteuid(),boundary=self.root)
        config.unlink();other=self.root/'other';other.write_text('stock');config.symlink_to(other)
        with self.assertRaises(ValueError):PROFILE.profile(config,owner=os.geteuid(),boundary=self.root)

    def test_live_maps_require_all_four_matching_inodes_and_reject_mixed(self):
        prefix,config=self.install();selected=PROFILE.profile(config,prefix,os.geteuid(),self.root)
        proc=self.root/'proc/123';proc.mkdir(parents=True)
        lines=[]
        for path in selected['mappings']:
            st=Path(path).stat()
            lines.append(f'1000-2000 r-xp 0 {os.major(st.st_dev):x}:{os.minor(st.st_dev):x} {st.st_ino} {path}')
        (proc/'maps').write_text('\n'.join(lines[:-1]))
        self.assertIsNone(GATE.mapped_libraries(123,selected,self.root/'proc'))
        (proc/'maps').write_text('\n'.join(lines))
        self.assertEqual(GATE.mapped_libraries(123,selected,self.root/'proc'),selected['mappings'])
        (proc/'maps').write_text('\n'.join(lines)+'\n1000-2000 r-xp 0 00:00 1 /usr/lib/libgbm.so.1.0.0')
        with self.assertRaisesRegex(RuntimeError,'mixed'):GATE.mapped_libraries(123,selected,self.root/'proc')

    def test_clean_environment_removes_global_loader_overrides(self):
        with patch.dict(os.environ,{'LD_PRELOAD':'evil','LD_LIBRARY_PATH':'evil',
                        'LD_AUDIT':'evil','LD_DEBUG':'all','ETNA_MESA_DEBUG':'evil','DRI_PRIME':'1',
                        '__EGL_VENDOR_LIBRARY_FILENAMES':'evil','DRIRC_CONFIGDIR':'evil'}):
            env=GATE.clean_environment(self.root)
        for key in ('LD_PRELOAD','LD_LIBRARY_PATH','LD_AUDIT','LD_DEBUG','ETNA_MESA_DEBUG','DRI_PRIME',
                    '__EGL_VENDOR_LIBRARY_FILENAMES','DRIRC_CONFIGDIR'):
            self.assertNotIn(key,env)

    def test_control_helpers_do_not_inherit_loader_or_feature_overrides(self):
        selected={'id':'stock','environment':{},'mappings':{}}
        environment={'LD_AUDIT':'evil','ETNA_MESA_DEBUG':'evil','DRI_PRIME':'1'}
        with patch.dict(os.environ,environment),patch.object(GATE.subprocess,'run',return_value=SimpleNamespace(stdout=json.dumps(selected)))as run:
            self.assertEqual(GATE.read_graphics_profile()['id'],'stock')
            self.assertEqual(set(run.call_args.kwargs['env']),{'PATH','LANG','LC_ALL'})
        replies=[SimpleNamespace(stdout='{"graphics_profile":"stock"}'),SimpleNamespace(stdout=json.dumps(selected))]
        with patch.dict(os.environ,environment),patch.object(UI,'installed_release'),\
                patch.object(UI,'client_environment',return_value={}),patch.object(UI.os,'execve'),\
                patch.object(UI.subprocess,'run',side_effect=replies)as run:
            UI.main()
            for call in run.call_args_list:
                self.assertEqual(set(call.kwargs['env']),{'PATH','LANG','LC_ALL'})


if __name__=='__main__':unittest.main()
