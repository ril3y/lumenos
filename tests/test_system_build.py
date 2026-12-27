#!/usr/bin/env python3
"""Source/image orchestration contracts; regular files only, no root/build/device."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import struct
import unittest

REPO = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), REPO / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


cmp = load('compare-builds')
pkg = load('package-system')
inputs = load('prepare-userspace')
metadata = load('normalize-image-metadata')
root_spec = importlib.util.spec_from_file_location('rootfs_receipt', REPO/'image/rootfs-receipt.py')
root_receipt = importlib.util.module_from_spec(root_spec);root_spec.loader.exec_module(root_receipt)
spec = importlib.util.spec_from_file_location('system_dependency_policy', REPO/'image/audit-mesa-dependencies.py')
dependencies = importlib.util.module_from_spec(spec);spec.loader.exec_module(dependencies)


class SystemContracts(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('LS_CONTROL_DIST'), 'reviewed ARM64 control helper required')
    def test_container_maps_explicit_sdk_readonly_without_running_docker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); sdk = root / 'prepared sdk'; sdk.mkdir()
            tools = root / 'bin'; tools.mkdir(); log = root / 'docker.jsonl'
            docker = tools / 'docker'
            docker.write_text('#!/usr/bin/python3\nimport json,os,sys\nwith open(os.environ["FAKE_DOCKER_LOG"],"a") as f:f.write(json.dumps(sys.argv[1:])+"\\n")\n')
            docker.chmod(0o755)
            env = dict(os.environ, PATH=str(tools)+os.pathsep+os.defpath, FAKE_DOCKER_LOG=str(log),
                       LUMENOS_GC520_SDK=str(root/'ignored-env-sdk'))
            env.pop('LUMENOS_MESA_ARCHIVE', None)
            result = subprocess.run(['bash', str(REPO/'scripts/build-in-container.sh'), 'image',
                                     '--profile', 'mirror-cma256', '--gc520-sdk', str(sdk), '--control-dist', str(Path(os.environ['LS_CONTROL_DIST']))],
                                    env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual([c[0] for c in calls], ['build','run'])
            run = calls[1]
            self.assertIn(f'type=bind,src={sdk},dst=/inputs/gc520-sdk,readonly', run)
            self.assertIn('LUMENOS_GC520_SDK=/inputs/gc520-sdk', run)
            self.assertIn(f"type=bind,src={Path(os.environ['LS_CONTROL_DIST']).resolve()},dst=/inputs/control-helper,readonly",run)
            self.assertEqual(run[-2:], ['--profile','mirror-cma256'])

    def test_container_refuses_missing_sdk_before_build_and_keeps_kernel_checks_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); tools=root/'bin'; tools.mkdir(); log=root/'docker.jsonl'
            docker=tools/'docker'
            docker.write_text('#!/usr/bin/python3\nimport json,os,sys\nwith open(os.environ["FAKE_DOCKER_LOG"],"a") as f:f.write(json.dumps(sys.argv[1:])+"\\n")\n')
            docker.chmod(0o755)
            env=dict(os.environ,PATH=str(tools)+os.pathsep+os.defpath,FAKE_DOCKER_LOG=str(log))
            env.pop('LUMENOS_MESA_ARCHIVE',None);env.pop('LUMENOS_GC520_SDK',None)
            for mode in ('image','reproducibility'):
                r=subprocess.run(['bash',str(REPO/'scripts/build-in-container.sh'),mode],env=env,capture_output=True,text=True)
                self.assertEqual(r.returncode,2)
                self.assertFalse(log.exists())
            for mode in ('kernel','checks'):
                r=subprocess.run(['bash',str(REPO/'scripts/build-in-container.sh'),mode],env=env,capture_output=True,text=True)
                self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(len(log.read_text().splitlines()),4)

    def test_expanded_root_receipt_binds_ext4_length_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'root.img';data=bytearray(4096)
            struct.pack_into('<I',data,1024+4,1);struct.pack_into('<I',data,1024+24,2)
            data[1024+56:1024+58]=b'\x53\xef';path.write_bytes(data)
            receipt=root_receipt.inspect(path)
            self.assertEqual(receipt['bytes'],4096);self.assertEqual(receipt['sha256'],hashlib.sha256(data).hexdigest())
            path.write_bytes(data+b'bad length')
            with self.assertRaisesRegex(ValueError,'length'):root_receipt.inspect(path)

    def test_fat_metadata_does_not_change_slot_or_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'boot.img'; data = bytearray(4096)
            struct.pack_into('<H', data, 11, 512); struct.pack_into('<H', data, 14, 1)
            data[16] = 1; struct.pack_into('<H', data, 17, 16); struct.pack_into('<H', data, 22, 1)
            data[510:512] = b'\x55\xaa'; data[1024:1035] = b'BOOT    SCR'
            data[1024 + 11] = 0x20; struct.pack_into('<HI', data, 1024 + 26, 2, 10)
            data[1536:1546] = b'boot bytes'; path.write_bytes(data)
            metadata.fat16_dates(path, 1793365601)
            changed = path.read_bytes(); self.assertEqual(changed[:1024], data[:1024])
            self.assertEqual(changed[1536:], data[1536:])
            self.assertEqual(changed[1024:1037], data[1024:1037])
            self.assertEqual(changed[1050:1056], data[1050:1056])
            self.assertNotEqual(changed[1038:1044], data[1038:1044])

    def test_shadow_epoch_preserves_locked_password(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'etc').mkdir(); path = root / 'etc/shadow'
            path.write_text('mirror:!:999:0:99999:7:::\n')
            metadata.shadow_dates(root, 1793365601)
            self.assertEqual(path.read_text(), f'mirror:!:{1793365601 // 86400}:0:99999:7:::\n')

    def test_exact_byte_comparison_and_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / 'one', Path(tmp) / 'two'; a.mkdir(); b.mkdir()
            (a / 'image').write_bytes(b'abc'); (b / 'image').write_bytes(b'abc')
            self.assertTrue(cmp.compare(a, b)['byte_identical'])
            (b / 'image').write_bytes(b'abd')
            self.assertFalse(cmp.compare(a, b)['byte_identical'])
            (b / 'extra').write_bytes(b'extra')
            self.assertIn('extra', cmp.compare(a, b)['differences'])

    def test_comparison_refuses_empty_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / 'one', Path(tmp) / 'two'; a.mkdir(); b.mkdir()
            with self.assertRaisesRegex(ValueError, 'empty'): cmp.compare(a, b)
            (a / 'escape').symlink_to(b)
            with self.assertRaisesRegex(ValueError, 'symlink'): cmp.compare(a, b)

    def test_locked_fetch_offline_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'wheel'
            with self.assertRaisesRegex(ValueError, 'missing'):
                inputs.fetch('https://unused.invalid/file', path, '0' * 64, offline=True)
            path.write_bytes(b'wheel')
            sha = hashlib.sha256(b'wheel').hexdigest()
            inputs.fetch('https://unused.invalid/file', path, sha, offline=True)
            path.write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                inputs.fetch('https://unused.invalid/file', path, sha, offline=True)

    def test_locked_fetch_refuses_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'other').write_bytes(b'bytes'); (root / 'file').symlink_to(root / 'other')
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                inputs.fetch('https://unused.invalid/file', root / 'file', hashlib.sha256(b'bytes').hexdigest(), True)

    def test_builder_snapshot_and_base_match_lock(self):
        lock = json.loads((REPO / 'build/locks/userspace.json').read_text())
        recipe = (REPO / 'build/containers/system.Containerfile').read_text()
        self.assertIn(lock['builder_base'], recipe)
        self.assertIn(lock['debian_mirror'].replace('https:', 'http:'), recipe)
        self.assertEqual(len(lock['inrelease_sha256']), 3)
        self.assertEqual({w['name'] for w in lock['wheels']}, {'numpy', 'opencv-python-headless'})
        for wheel in lock['wheels']:
            self.assertTrue(wheel['filename'].endswith('aarch64.whl'))
            self.assertEqual(len(wheel['sha256']), 64)
            self.assertNotIn('musllinux', wheel['filename'])

    def fixture(self, root):
        kernel, image = root / 'kernel', root / 'image'; kernel.mkdir(); image.mkdir()
        release = '6.18.60-lumenos-cma256'
        for name in ('Image', 'imx8mm-mirror.dtb', 'config', 'modules-' + release + '.tar.gz', 'COPYING'):
            (kernel / name).write_bytes(name.encode())
        (kernel / 'LICENSES').mkdir(); (kernel / 'LICENSES/GPL-2.0').write_text('license fixture')
        kman = {'state': 'compiled-and-offline-checked', 'profile': 'mirror-cma256', 'kernelrelease': release,
                'artifacts': {str(p.relative_to(kernel)): pkg.digest(p) for p in kernel.rglob('*') if p.is_file()}}
        (kernel / 'kernel-build.json').write_text(json.dumps(kman))
        component = {'kernel_release': release, 'boot_components': [
            {'name': name, 'sha256': pkg.digest(kernel / name)} for name in ('Image', 'imx8mm-mirror.dtb')]}
        lock=json.loads((REPO/'build/locks/mesa.json').read_text())
        mesa={'schema':1,'id':lock['id'],'state':'installed','prefix':lock['install_prefix'],
              'archive_sha256':lock['archive_sha256'],'archive_bytes':lock['archive_bytes'],
              'version':lock['version'],'source_sha256':lock['source_sha256'],
              'extra_commit':lock['extra_commit'],'patch_sha256':lock['patch_sha256'],
              'qualification':lock['qualification'],'default_profile':'stock',
              'symlinks':{},
              'files':{n:{'bytes':64,'sha256':'0'*64} for n in (
                  'lib/libEGL_mesa.so.0.0.0','lib/libgbm.so.1.0.0',
                  'lib/libgallium-26.3.1.so','lib/gbm/dri_gbm.so')}}
        mesa['files'].update({'share/licenses/mesa/'+n:r for n,r in lock['license_files'].items()})
        # This is a metadata-only package fixture, not a real rootfs/ARM artifact.
        import hashlib
        mesa['license_manifest_sha256']=hashlib.sha256(json.dumps(lock['license_files'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
        component['mesa']=mesa
        report={'schema':1,'status':'static-dependency-version-pass',
                'target_ELF_executed':False,'DRM_or_GPU_opened':False,
                'dynamic_symbol_resolution_checked':False,'loader_cache_and_hwcaps_modeled':False,
                'mesa_receipt_sha256':dependencies.receipt_digest(mesa),
                'objects':[{'path':mesa['prefix'].lstrip('/')+'/'+n,**mesa['files'][n],
                            'providers':{},'required_versions':{}} for n in dependencies.PREP.LIBRARIES]}
        component['mesa_static_dependencies']=report
        (image/'mesa-static-dependencies.json').write_text(json.dumps(report))
        (image/'mesa-component.json').write_text(json.dumps(mesa))
        spec = importlib.util.spec_from_file_location('release_web_fixture', REPO/'image/prepare-web-kiosk.py')
        web_policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(web_policy)
        staged = root/'web-root'; (staged/'home/mirror').mkdir(parents=True)
        zone=staged/'usr/share/zoneinfo/America/New_York';zone.parent.mkdir(parents=True);zone.write_bytes(b'tz fixture')
        web=web_policy.install(staged)
        component['web']=web
        required={line.strip() for line in (REPO/'image/required-web-packages.txt').read_text().splitlines()
                  if line.strip() and not line.startswith('#')}
        component['web_packages']={'target_architecture':'arm64','packages':[
            {'package':p,'architecture':'arm64','version':'fixture'} for p in sorted(required)]}
        (image/'web-component.json').write_text(json.dumps(web))
        (image/'image-web-packages.json').write_text(json.dumps(component['web_packages']))
        (image/'rootfs-layout.json').write_text(json.dumps({'schema':1,'filesystem':'ext4','bytes':4096,'block_bytes':4096,'sha256':'a'*64}))
        spec=importlib.util.spec_from_file_location('hardware_package_fixture',REPO/'image/hardware-acceptance-policy.py')
        policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)
        hardware={'schema_version':1,'target_architecture':'arm64','packages':[
            {'package':name,'architecture':'arm64','version':'fixture'} for name in sorted(policy.required_packages())]}
        component['hardware_acceptance_packages']=hardware
        component['files']=policy.fixture_records()
        (image/'image-hardware-acceptance-packages.json').write_text(json.dumps(hardware))
        # GC520 metadata-only fixture: no target ELF is loaded/executed.
        spec = importlib.util.spec_from_file_location('release_gc520_fixture', REPO/'image/audit-gc520-dependencies.py')
        gp = importlib.util.module_from_spec(spec); spec.loader.exec_module(gp)
        sources=gp.P.source_files()
        gc={**gp.P.POLICY,'source_files':sources,'source_sha256':gp.P.digest(sources),
            'sdk_lock_sha256':hashlib.sha256((REPO/'build/locks/gc520-sdk.json').read_bytes()).hexdigest(),
            'build':{'compiler':'aarch64-linux-gnu-gcc','strict_link':True,'target_execution':False},'files':{}}
        for name,mode in gp.P.FILES.items():
            body=(REPO/'gc520-runtime'/gp.P.STATIC[name]).read_bytes() if name in gp.P.STATIC else bytes(64)
            gc['files'][name]={'bytes':len(body),'sha256':hashlib.sha256(body).hexdigest(),'mode':mode}
        gr={'schema':1,'status':'static-dependency-version-pass','target_ELF_executed':False,'DRM_or_GPU_opened':False,
            'dynamic_symbol_resolution_checked':False,'loader_cache_and_hwcaps_modeled':False,
            'gc520_receipt_sha256':gp.P.digest(gc),'manual_plugin_seeds':list(gp.PLUGINS),'interpreter_seed':'lib/ld-linux-aarch64.so.1',
            'objects':[{'path':gp.P.PREFIX+'/'+name,'bytes':gc['files'][name]['bytes'],'sha256':gc['files'][name]['sha256'],'providers':{},'required_versions':{}} for name in gp.P.ELFS]}
        gr['objects'].extend({'path':name,'bytes':64,'sha256':'0'*64,'providers':{},'required_versions':{}} for name in (*gp.PLUGINS,'lib/ld-linux-aarch64.so.1'))
        required={line.strip() for line in (REPO/'image/required-gc520-packages.txt').read_text().splitlines() if line.strip() and not line.startswith('#')}
        gm={'target_architecture':'arm64','packages':[{'package':name,'architecture':'arm64','version':'fixture'} for name in sorted(required)]}
        component.update(gc520=gc,gc520_static_dependencies=gr,gc520_packages=gm)
        for name,value in [('gc520-component.json',gc),('gc520-static-dependencies.json',gr),('image-gc520-packages.json',gm)]:
            (image/name).write_text(json.dumps(value))
        (image/'gc520-tests-0.1.0.tar.xz').write_bytes(b'source-only test bundle fixture')
        (image / 'build-components.json').write_text(json.dumps(component))
        (image / 'mirror-rootfs.img.xz').write_bytes(b'generic compressed image fixture')
        (image / 'mirror-boot.img').write_bytes(b'generic base boot fixture')
        (image / 'image-gpu-packages.json').write_text('{}')
        (image / 'artifact-manifest.json').write_text(json.dumps({'artifacts': [
            {'name': p.name, 'sha256': pkg.digest(p)} for p in image.iterdir()]}))
        return kernel, image

    def test_generic_bundle_contains_source_receipts_and_no_prebuilt_or_captures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); kernel, image = self.fixture(root)
            result = pkg.package(kernel, image, root / 'dist')
            self.assertIn('kernel/Image', result['files'])
            self.assertIn('source/kernel/config/profiles.json', result['files'])
            self.assertIn('source/image/required-hardware-acceptance-packages.txt',result['files'])
            self.assertIn('image/image-hardware-acceptance-packages.json',result['files'])
            self.assertIn('source/rootfs/overlay/usr/share/lumenos/acceptance/fixtures/manifest.json',result['files'])
            self.assertFalse(result['per_unit_firmware_shipped'])
            self.assertFalse(any('prebuilt/' in p or p.endswith('boot_a-snapshot.img') for p in result['files']))

    def test_a_slot_bundle_carries_the_pinned_ab1_host_tool_closure(self):
        import hashlib, importlib.util
        spec = importlib.util.spec_from_file_location('ab_host_tools', REPO / 'image/ab/host-tools.py')
        tools = importlib.util.module_from_spec(spec); spec.loader.exec_module(tools)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); kernel, image = self.fixture(root)
            slot = root / 'slot'; slot.mkdir()
            files = {}
            for name in pkg.SLOT_FILES:
                (slot / name).write_bytes(name.encode() * 10)
                files[name] = {'bytes': (slot / name).stat().st_size, 'sha256': pkg.digest(slot / name)}
            raw = json.dumps({'schema': 1, 'layout': 'ab-1', 'files': files}).encode()
            (slot / 'slot.json').write_bytes(raw)
            layout = json.loads((image / 'rootfs-layout.json').read_text())
            receipt = root / 'ab-slot-build.json'
            receipt.write_text(json.dumps({'slot_json': {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()},
                                           'rootfs': {'sha256': layout.get('sha256')}}))
            result = pkg.package(kernel, image, root / 'dist', slot, receipt)
            for name in tools.FILES + ('closure.json',):
                self.assertIn('tools/ab-1/' + name, result['files'])
            closure = tools.verify(root / 'dist/tools/ab-1')
            for name, digest in closure['files'].items():
                self.assertEqual(result['files']['tools/ab-1/' + name], digest)
            self.assertIn('tools/image/flash-mirror.py', result['files'])           # single-root tools unchanged
            plain = pkg.package(kernel, image, root / 'dist-plain')
            self.assertFalse(any(p.startswith('tools/ab-1/') for p in plain['files']))   # only with a slot

    def test_bundle_refuses_missing_changed_or_duplicate_corpus_after_rehash(self):
        for change in ('missing', 'changed', 'duplicate'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp); kernel,image=self.fixture(root)
                path=image/'build-components.json'; data=json.loads(path.read_text())
                if change=='missing':del data['files']
                elif change=='changed':data['files'][0]['sha256']='0'*64
                else:data['files'].append(data['files'][0])
                path.write_text(json.dumps(data))
                manifest=image/'artifact-manifest.json'; declared=json.loads(manifest.read_text())
                for row in declared['artifacts']:row['sha256']=pkg.digest(image/row['name'])
                manifest.write_text(json.dumps(declared))
                with self.assertRaisesRegex(ValueError,'fixture producer'):
                    pkg.package(kernel,image,root/'dist')

    def test_bundle_refuses_missing_or_unbound_hardware_diagnostics_after_rehash(self):
        for change in ('missing','package','architecture','producer'):
            with self.subTest(change=change),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);kernel,image=self.fixture(root)
                path=image/'image-hardware-acceptance-packages.json'
                receipt=json.loads(path.read_text());components=json.loads((image/'build-components.json').read_text())
                if change=='missing':path.unlink()
                elif change=='producer':components['hardware_acceptance_packages']=None
                else:
                    if change=='package':receipt['packages'].pop()
                    else:receipt['target_architecture']='amd64'
                    path.write_text(json.dumps(receipt));components['hardware_acceptance_packages']=receipt
                (image/'build-components.json').write_text(json.dumps(components))
                manifest=json.loads((image/'artifact-manifest.json').read_text())
                manifest['artifacts']=[row for row in manifest['artifacts'] if (image/row['name']).exists()]
                for row in manifest['artifacts']:row['sha256']=pkg.digest(image/row['name'])
                (image/'artifact-manifest.json').write_text(json.dumps(manifest))
                with self.assertRaises(ValueError):pkg.package(kernel,image,root/'dist')
                self.assertFalse((root/'dist').exists())

    def test_bundle_refuses_gc520_missing_false_or_unbound_even_after_rehash(self):
        for change in ('missing','false-ready','producer','report','package'):
            with self.subTest(change=change),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);kernel,image=self.fixture(root)
                receipt=json.loads((image/'gc520-component.json').read_text())
                components=json.loads((image/'build-components.json').read_text())
                if change=='missing':
                    (image/'gc520-component.json').unlink()
                elif change in ('false-ready','producer'):
                    receipt['hardware_qualified']=True if change=='false-ready' else False
                    if change=='producer':receipt['source_files'][next(iter(receipt['source_files']))]['sha256']='0'*64
                    if change=='producer':
                        import hashlib
                        receipt['source_sha256']=hashlib.sha256(json.dumps(receipt['source_files'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
                    (image/'gc520-component.json').write_text(json.dumps(receipt));components['gc520']=receipt
                elif change=='report':
                    report=components['gc520_static_dependencies'];report['dynamic_symbol_resolution_checked']=True
                    (image/'gc520-static-dependencies.json').write_text(json.dumps(report))
                else:
                    manifest=components['gc520_packages'];manifest['packages']=[]
                    (image/'image-gc520-packages.json').write_text(json.dumps(manifest))
                (image/'build-components.json').write_text(json.dumps(components))
                manifest=json.loads((image/'artifact-manifest.json').read_text())
                manifest['artifacts']=[x for x in manifest['artifacts'] if (image/x['name']).exists()]
                for x in manifest['artifacts']:x['sha256']=pkg.digest(image/x['name'])
                (image/'artifact-manifest.json').write_text(json.dumps(manifest))
                with self.assertRaises(ValueError):pkg.package(kernel,image,root/'dist')
                self.assertFalse((root/'dist').exists())

    def test_bundle_refuses_image_without_mesa_component(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);kernel,image=self.fixture(root)
            (image/'mesa-component.json').unlink()
            data=json.loads((image/'build-components.json').read_text());data.pop('mesa')
            (image/'build-components.json').write_text(json.dumps(data))
            manifest=json.loads((image/'artifact-manifest.json').read_text())
            manifest['artifacts']=[x for x in manifest['artifacts']if x['name']!='mesa-component.json']
            for item in manifest['artifacts']:item['sha256']=pkg.digest(image/item['name'])
            (image/'artifact-manifest.json').write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError,'required'):
                pkg.package(kernel,image,root/'dist')
            self.assertFalse((root/'dist').exists())

    def test_bundle_refuses_mesa_mismatch_or_false_producer_even_with_updated_hashes(self):
        for change in ('mismatch','false-producer','missing-license'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as tmp:
                root=Path(tmp);kernel,image=self.fixture(root)
                receipt=json.loads((image/'mesa-component.json').read_text())
                if change=='missing-license':receipt['files'].pop('share/licenses/mesa/license.rst')
                else:receipt['source_sha256']='0'*64
                (image/'mesa-component.json').write_text(json.dumps(receipt))
                if change!='mismatch':
                    components=json.loads((image/'build-components.json').read_text())
                    components['mesa']=receipt;(image/'build-components.json').write_text(json.dumps(components))
                manifest=json.loads((image/'artifact-manifest.json').read_text())
                for entry in manifest['artifacts']:entry['sha256']=pkg.digest(image/entry['name'])
                (image/'artifact-manifest.json').write_text(json.dumps(manifest))
                with self.assertRaises(ValueError):pkg.package(kernel,image,root/'dist')
                self.assertFalse((root/'dist').exists())

    def test_bundle_refuses_stale_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); kernel, image = self.fixture(root)
            data = json.loads((image / 'build-components.json').read_text()); data['kernel_release'] = 'old'
            (image / 'build-components.json').write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, 'release mismatch'): pkg.package(kernel, image, root / 'dist')
            self.assertFalse((root / 'dist').exists())

    def test_artifact_generator_includes_required_mesa_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);kernel,image=self.fixture(root)
            self.assertEqual(dependencies.PROFILE.main(['artifacts','--directory',str(image)]),0)
            result=pkg.package(kernel,image,root/'dist')
            self.assertIn('image/mesa-component.json',result['files'])
            self.assertIn('image/mesa-static-dependencies.json',result['files'])

    def test_bundle_refuses_missing_or_overclaimed_static_report_before_output(self):
        for change in ('missing','mismatch','runtime-claim','wrong-seed'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as tmp:
                root=Path(tmp);kernel,image=self.fixture(root)
                path=image/'mesa-static-dependencies.json'
                if change=='missing':path.unlink()
                else:
                    report=json.loads(path.read_text())
                    if change=='runtime-claim':report['dynamic_symbol_resolution_checked']=True
                    elif change=='wrong-seed':report['objects'][0]['sha256']='1'*64
                    else:report['mesa_receipt_sha256']='0'*64
                    path.write_text(json.dumps(report))
                    if change!='mismatch':
                        components=json.loads((image/'build-components.json').read_text())
                        components['mesa_static_dependencies']=report
                        (image/'build-components.json').write_text(json.dumps(components))
                manifest=json.loads((image/'artifact-manifest.json').read_text())
                manifest['artifacts']=[x for x in manifest['artifacts']if (image/x['name']).exists()]
                for entry in manifest['artifacts']:entry['sha256']=pkg.digest(image/entry['name'])
                (image/'artifact-manifest.json').write_text(json.dumps(manifest))
                with self.assertRaises(ValueError):pkg.package(kernel,image,root/'dist')
                self.assertFalse((root/'dist').exists())

    def test_bundle_refuses_kernel_module_archive_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); kernel, image = self.fixture(root)
            next(kernel.glob('modules-*.tar.gz')).write_bytes(b'wrong module set')
            with self.assertRaisesRegex(ValueError, 'kernel artifact mismatch'): pkg.package(kernel, image, root / 'dist')

    def test_bundle_refuses_changed_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); kernel, image = self.fixture(root)
            (image / 'mirror-boot.img').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'artifact hash'): pkg.package(kernel, image, root / 'dist')


if __name__ == '__main__':
    unittest.main()
