"""Host-only packaging/refusal tests. No target ELF, GPU, codec or socket executes."""
import copy,hashlib,importlib.util,json,os,shutil,tempfile,unittest
from pathlib import Path
from unittest import mock
REPO=Path(__file__).resolve().parents[1]
def load(name,path):
 s=importlib.util.spec_from_file_location(name,REPO/path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
P=load('gc520_test_prepare','image/prepare-gc520.py');A=load('gc520_test_audit','image/audit-gc520-dependencies.py');B=load('gc520_test_build','gc520-runtime/build.py');S=load('gc520_test_sdk','scripts/prepare-gc520-sdk.py')
def fixture_dist(dist):
 sources=P.source_files();files={}
 for name,mode in P.FILES.items():
  if name in P.STATIC:b=P.regular(REPO/'gc520-runtime'/P.STATIC[name])
  else:
   b=bytearray(64);b[:6]=b'\x7fELF\x02\x01';b[16:18]=(2 if name.startswith('bin/') else 3).to_bytes(2,'little');b[18:20]=(183).to_bytes(2,'little');b=bytes(b)
  path=dist/'prefix'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b);path.chmod(mode)
  files[name]={'bytes':len(b),'mode':mode,'sha256':hashlib.sha256(b).hexdigest()}
 r={**P.POLICY,'files':files,'source_files':sources,'source_sha256':P.digest(sources),'sdk_lock_sha256':hashlib.sha256(P.regular(REPO/'build/locks/gc520-sdk.json')).hexdigest(),'build':{'compiler':'aarch64-linux-gnu-gcc','strict_link':True,'target_execution':False}}
 (dist/'gc520-build.json').write_text(json.dumps(r));return r
class Receipt(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.base=Path(self.t.name);self.root=self.base/'root';self.root.mkdir();self.dist=self.base/'dist';self.dist.mkdir();self.r=fixture_dist(self.dist)
 def tearDown(self):self.t.cleanup()
 def test_install_inventory_no_tests_units_markers_or_media(self):
  r=P.install(self.root,self.dist);self.assertEqual(r,self.r);P.validate_root(self.root,r,owner=os.geteuid())
  self.assertFalse(r['default_enabled']);self.assertFalse(r['hardware_qualified']);self.assertEqual(len(list((self.root/P.PREFIX).rglob('component.json'))),1)
  self.assertFalse((self.root/'etc').exists());self.assertFalse((self.root/'usr').exists())
 def test_restrictive_umask_does_not_make_component_inaccessible(self):
  prior=os.umask(0o077)
  try:r=P.install(self.root,self.dist)
  finally:os.umask(prior)
  P.validate_root(self.root,r,owner=os.geteuid())
  self.assertEqual((self.root/'opt/lumenos/gc520').stat().st_mode&0o777,0o755)
  (self.root/'opt/lumenos/gc520').chmod(0o700)
  with self.assertRaises(ValueError):P.validate_root(self.root,r,owner=os.geteuid())
 def test_receipt_cannot_rehash_away_source_or_policy(self):
  for key,value in [('hardware_qualified',True),('default_enabled',True),('autoplay',True),('abi',2),('producer','fixture'),('architecture','amd64'),('target_ELF_executed',True),('sdk_lock_sha256','0'*64)]:
   r=copy.deepcopy(self.r);r[key]=value
   with self.subTest(key=key),self.assertRaises(ValueError):P.validate_receipt(r)
  r=copy.deepcopy(self.r);r['source_files'][next(iter(r['source_files']))]['sha256']='0'*64;r['source_sha256']=P.digest(r['source_files'])
  with self.assertRaises(ValueError):P.validate_receipt(r)
 def test_missing_extra_header_or_wrong_mode(self):
  for kind in ('missing','extra','mode','header'):
   r=copy.deepcopy(self.r)
   if kind=='missing':r['files'].pop(next(iter(P.ELFS)))
   if kind=='extra':r['files']['test.bin']=next(iter(r['files'].values()))
   if kind=='mode':r['files'][next(iter(P.ELFS))]['mode']=0o777
   if kind=='header':r['files']['include/lumenos-gc520.h']['sha256']='0'*64
   with self.subTest(kind=kind),self.assertRaises(ValueError):P.validate_receipt(r)
 def test_payload_corruption_precedes_destination_mutation(self):
  path=self.dist/'prefix'/next(iter(P.ELFS));path.write_bytes(b'bad')
  with self.assertRaises(ValueError):P.install(self.root,self.dist)
  self.assertEqual(list(self.root.iterdir()),[])
 def test_wrong_elf_arch_even_with_updated_digest(self):
  name=next(iter(P.ELFS));path=self.dist/'prefix'/name;b=bytearray(path.read_bytes());b[18:20]=(62).to_bytes(2,'little');path.write_bytes(b);self.r['files'][name]['sha256']=hashlib.sha256(b).hexdigest();(self.dist/'gc520-build.json').write_text(json.dumps(self.r))
  with self.assertRaises(ValueError):P.install(self.root,self.dist)
  self.assertFalse((self.root/'opt').exists())
 def test_destinations_reject_parent_and_payload_symlinks(self):
  (self.root/'opt').symlink_to(self.base/'elsewhere')
  with self.assertRaises(ValueError):P.install(self.root,self.dist)
  self.assertFalse((self.base/'elsewhere').exists());(self.root/'opt').unlink()
  path=self.dist/'prefix'/next(iter(P.ELFS));path.unlink();path.symlink_to('/dev/null')
  with self.assertRaises((OSError,ValueError)):P.install(self.root,self.dist)
 def test_existing_prefix_and_baked_session_refused(self):
  # Activation is image policy (check-image-profile media_activation); a per-boot
  # session receipt must never be baked into an image.
  target=self.root/'run/lumenos/gc520/session';target.parent.mkdir(parents=True);target.write_text('x')
  with self.assertRaises(ValueError):P.install(self.root,self.dist)
  target.unlink();P.install(self.root,self.dist)
  with self.assertRaises(ValueError):P.install(self.root,self.dist)
 def test_root_mutations_refused(self):
  r=P.install(self.root,self.dist);target=self.root/P.PREFIX/'lib/liblumenos-gc520.so.1'
  target.chmod(0o777)
  with self.assertRaises(ValueError):P.validate_root(self.root,r,owner=os.geteuid())
  target.chmod(0o644);target.write_bytes(b'bad')
  with self.assertRaises(ValueError):P.validate_root(self.root,r,owner=os.geteuid())
 def test_receipt_identity_and_ownership_revalidated(self):
  r=P.install(self.root,self.dist)
  with self.assertRaises(ValueError):P.validate_root(self.root,r,owner=os.geteuid()+1)
  target=self.root/P.PREFIX/'component.json';target.write_text('{}')
  with self.assertRaises(ValueError):P.validate_root(self.root,r,owner=os.geteuid())
 def test_reader_refuses_nonarm_elf_without_execution(self):
  f=self.base/'binary';f.write_bytes(b'\x7fELF'+bytes(60))
  with mock.patch.object(A.subprocess,'run') as execute,self.assertRaises(ValueError):A.read_elf(f)
  execute.assert_not_called()
 def test_sdk_bad_manifest_refused_before_build_output(self):
  sdk=self.base/'sdk';sdk.mkdir();(sdk/'sdk.json').write_text('{}');out=self.base/'out'
  with mock.patch.object(B.subprocess,'run') as execute,self.assertRaises(ValueError):B.build(sdk,out)
  execute.assert_not_called();self.assertFalse(out.exists())
 def test_sdk_lock_constraints(self):
  lock=json.loads((REPO/'build/locks/gc520-sdk.json').read_text());S.records(lock)
  for kind in ('digest','url','duplicate','arch'):
   r=copy.deepcopy(lock)
   if kind=='digest':r['packages'][0]['sha256']='x'*64
   if kind=='url':r['packages'][0]['url']='file:///etc/shadow'
   if kind=='duplicate':r['packages'].append(r['packages'][0])
   if kind=='arch':r['packages'][0]['arch']='native'
   with self.subTest(kind=kind),self.assertRaises(ValueError):S.records(r)
 def test_report_receipt_seed_and_provider_mutations(self):
  report={'schema':1,'status':'static-dependency-version-pass','target_ELF_executed':False,'DRM_or_GPU_opened':False,'dynamic_symbol_resolution_checked':False,'loader_cache_and_hwcaps_modeled':False,'gc520_receipt_sha256':P.digest(self.r),'manual_plugin_seeds':list(A.PLUGINS),'interpreter_seed':'lib/ld-linux-aarch64.so.1',
   'objects':[{'path':P.PREFIX+'/'+name,'bytes':self.r['files'][name]['bytes'],'sha256':self.r['files'][name]['sha256'],'providers':{},'required_versions':{}} for name in P.ELFS]}
  report['objects'].extend({'path':name,'bytes':64,'sha256':'0'*64,'providers':{},'required_versions':{}} for name in (*A.PLUGINS,'lib/ld-linux-aarch64.so.1'))
  A.validate_report(report,self.r)
  for change in ('receipt','claim','seed','plugin','interpreter','provider','duplicate','version'):
   bad=copy.deepcopy(report)
   if change=='receipt':bad['gc520_receipt_sha256']='0'*64
   if change=='claim':bad['dynamic_symbol_resolution_checked']=True
   if change=='seed':bad['objects'][0]['sha256']='0'*64
   if change=='plugin':bad['manual_plugin_seeds']=[]
   if change=='interpreter':bad['objects'].pop()
   if change=='provider':bad['objects'][0]['providers']={'libc.so.6':'missing'}
   if change=='duplicate':bad['objects'].append(bad['objects'][0])
   if change=='version':bad['objects'][0]['required_versions']={'libc.so.6':['GLIBC_2.41']}
   with self.subTest(change=change),self.assertRaises(ValueError):A.validate_report(bad,self.r)
 def test_runtime_packages_and_no_global_gpu_contract_change(self):
  required={s.strip() for s in (REPO/'image/required-gc520-packages.txt').read_text().splitlines() if s.strip() and not s.startswith('#')}
  manifest={'target_architecture':'arm64','packages':[{'package':p,'architecture':'arm64','version':'fixture'} for p in required]};P.validate_packages(manifest)
  manifest['packages'].pop()
  with self.assertRaises(ValueError):P.validate_packages(manifest)
 def test_sdk_receipt_rehash_cannot_replace_locked_header(self):
  sdk=self.base/'sdk';sdk.mkdir();header=sdk/'sysroot-arm64/test.h';header.parent.mkdir();header.write_bytes(b'one')
  files={'sysroot-arm64/test.h':{'bytes':3,'sha256':hashlib.sha256(b'one').hexdigest()}}
  repo=self.base/'repo';(repo/'build/locks').mkdir(parents=True);lock={'packages':[],'files_count':1,'files_sha256':P.digest(files)};lockpath=repo/'build/locks/gc520-sdk.json';lockpath.write_text(json.dumps(lock))
  r={'lock_sha256':hashlib.sha256(lockpath.read_bytes()).hexdigest(),'packages':[],'files':files,'target_ELF_executed':False,'maintainer_scripts_executed':False};(sdk/'sdk.json').write_text(json.dumps(r))
  with mock.patch.object(B,'REPO',repo):
   B.sdk_check(sdk)
   header.write_bytes(b'two');r['files']['sysroot-arm64/test.h']['sha256']=hashlib.sha256(b'two').hexdigest();(sdk/'sdk.json').write_text(json.dumps(r))
   with self.assertRaises(ValueError):B.sdk_check(sdk)
 def test_guard_declines_product_and_cross_elf_before_spawn(self):
  guard=REPO/'gc520-runtime/tests/check_host.py'
  text=guard.read_text();self.assertIn('refuse non-fake/non-native ELF before binfmt',text)
  # Guard unit execution uses patched argv/check_output; it never executes a product.
  import runpy,sys
  f=self.base/'lumenos-gc520-player';f.write_bytes(b'\x7fELF\x02\x01'+bytes(58))
  with mock.patch.object(sys,'argv',[str(guard),str(f)]),mock.patch('subprocess.check_output') as execute,self.assertRaises(SystemExit):runpy.run_path(str(guard),run_name='__main__')
  execute.assert_not_called()
if __name__=='__main__':unittest.main()
