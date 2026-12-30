"""Explicit producer-only schema2 through real packager/tar/statement/channel tools."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_make_candidate as T

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT/path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


S = load('format2_statement_test', 'image/make-release-statement.py')
C = load('format2_channel_test', 'scripts/make-os-channel.py')
P = load('format2_prepare_test', 'image/prepare-os-release.py')
PLAN = load('format2_plan_test', 'image/plan-candidate-format2.py')
F = S._MC.FMT
D = load('format2_export_test', 'scripts/package-download.py')
VERSION = '9.1.2'
REPO = 'ril3y/lumenos'


class ProducerFormat2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp()); cls.work = T.build_work(cls.tmp/'work', version=VERSION)
        cls.legacy = cls.tmp/'legacy'
        T.MC.make(cls.work, cls.legacy, T.TAG, REPO, T.COMMIT)
        shutil.rmtree(cls.work/'dist')
        T.PKG.package(cls.work/'kernel/dist', cls.work/'image/dist', cls.work/'dist',
                      cls.work/'ab-slot', cls.work/'ab-slot-build.json', 2, REPO, T.TAG)
        cls.candidate = cls.tmp/'candidate'
        T.MC.make(cls.work, cls.candidate, T.TAG, REPO, T.COMMIT, installer_format=2)
        cls.key = cls.tmp/'key'
        subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(cls.key)],check=True)
        cls.signers = cls.tmp/'allowed_signers'
        cls.signers.write_text('lumenos-release namespaces="lumenos-release,lumenos-os-update" '+cls.key.with_suffix('.pub').read_text())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def clone(self, source=None):
        path = Path(tempfile.mkdtemp(dir=self.tmp)); path.rmdir()
        shutil.copytree(source or self.candidate,path)
        self.addCleanup(shutil.rmtree,path)
        return path

    def rewrite(self, candidate, edit):
        """Re-pin outer archive after editing metadata: tests independent inner checks."""
        desc_path = candidate/'candidate-descriptor.json'; desc=F.strict(desc_path.read_bytes())
        archive=candidate/desc['github']['asset']
        with tarfile.open(archive) as tar:
            members={m.name:tar.extractfile(m).read() for m in tar}
        edit(members)
        manifest=F.strict(members['release-manifest.json'])
        manifest['files']={n:hashlib.sha256(raw).hexdigest() for n,raw in members.items() if n not in ('release-manifest.json','SHA256SUMS')}
        members['release-manifest.json']=F.canonical(manifest)
        members['SHA256SUMS']=''.join(hashlib.sha256(raw).hexdigest()+'  '+name+'\n' for name,raw in sorted(members.items()) if Path(name).name!='SHA256SUMS').encode()
        with tarfile.open(archive,'w',format=tarfile.USTAR_FORMAT) as tar:
            for name,raw in sorted(members.items()):
                info=tarfile.TarInfo(name);info.size=len(raw);tar.addfile(info,io.BytesIO(raw))
        desc['archive']=F.file_pin(archive);desc['release_manifest_sha256']=hashlib.sha256(members['release-manifest.json']).hexdigest()
        if desc['schema'] == 2 and F.EXTERNAL in members:desc['ab_slot_source']={'kind':'external-ab-slot','member':F.EXTERNAL,**F.pin(members[F.EXTERNAL])}
        desc_path.write_bytes(F.canonical(desc))

    def test_candidate_external_source_kind_is_exact(self):
        c=self.clone();path=c/'candidate-descriptor.json';d=F.strict(path.read_bytes())
        d['ab_slot_source']['kind']='other-external-kind';path.write_bytes(F.canonical(d))
        with self.assertRaisesRegex(S.Refused,'external candidate source invalid'):S.build(c,VERSION)

    def test_external_receipt_pin_matches_archived_receipt(self):
        c=self.clone()
        def mutate(m):
            external=F.strict(m[F.EXTERNAL]);external['slot_build']['sha256']='0'*64
            m[F.EXTERNAL]=F.canonical(external)
        self.rewrite(c,mutate)
        with self.assertRaisesRegex(S.Refused,'external receipt pin differs'):S.build(c,VERSION)

    def test_external_slot_json_pin_is_signed_and_enforced(self):
        c=self.clone()
        def mutate(m):
            external=F.strict(m[F.EXTERNAL]);external['slot_files']['slot.json']['sha256']='0'*64
            m[F.EXTERNAL]=F.canonical(external)
        self.rewrite(c,mutate)
        with self.assertRaisesRegex(S.Refused,'^external flat file differs: slot.json$'):
            S.build(c,VERSION)

    def test_format1_rejects_external_member_and_schema2_manifest(self):
        for which in ('external-member','schema2-manifest'):
            with self.subTest(which=which):
                c=self.clone(self.legacy)
                def mutate(m):
                    if which=='external-member':
                        # Keep schema1 descriptor with no ab_slot_source. This is
                        # a valid extra inventory row; only format isolation refuses.
                        m[F.EXTERNAL]=b'foreign external metadata'
                    else:
                        manifest=F.strict(m['release-manifest.json']);manifest['schema']=2
                        m['release-manifest.json']=F.canonical(manifest)
                self.rewrite(c,mutate)
                with self.assertRaisesRegex(S.Refused,'mixed installer format'):S.build(c,VERSION)

    def test_reread_slot_json_bytes_are_compared_with_external_pin(self):
        c=self.clone();path=c/'ab-slot/slot.json';old=path.read_bytes();read=F.read_small
        def changed_after_pin(leaf,limit):
            self.assertEqual(Path(leaf),path)
            path.write_bytes(old+b' ')  # Same parsed fields, different signed bytes.
            return read(leaf,limit)
        with mock.patch.object(F,'read_small',side_effect=changed_after_pin):
            with self.assertRaisesRegex(S.Refused,'external slot.json bytes changed after pinning'):
                S.build(c,VERSION)

    def test_default_format1_export_retains_prechange_golden_bytes(self):
        # Golden produced by e005132's exporter from this exact synthetic bundle.
        # It catches tar order/header/record/default-format byte changes.
        with tempfile.TemporaryDirectory(dir=self.tmp) as directory:
            root=Path(directory);bundle=root/'bundle';bundle.mkdir();raw=b'legacy fixture\n'
            (bundle/'payload').write_bytes(raw)
            manifest={'schema':1,'per_unit_firmware_shipped':False,'hardware_qualified':False,
                      'files':{'payload':hashlib.sha256(raw).hexdigest()}}
            mr=F.canonical(manifest);(bundle/'release-manifest.json').write_bytes(mr)
            (bundle/'SHA256SUMS').write_text(hashlib.sha256(raw).hexdigest()+'  payload\n'+hashlib.sha256(mr).hexdigest()+'  release-manifest.json\n')
            result=D.export(bundle,root/'legacy.tar',REPO,'legacy-fixture')
            self.assertEqual(result,{'schema':1,'repository':REPO,'tag':'legacy-fixture','asset':'legacy.tar',
                'bytes':10240,'sha256':'5fd22c02454fa0a2a1f6106884f97b712dab6ff7e18827d16dbf934bcc4058c5',
                'release_manifest_sha256':'27ad3305c575c6ca0027f76483bc486cd9be496a7a36cd941c0a46cebcb15f3d'})

    def test_required_bounds_and_unknown_fields_refuse(self):
        c=self.clone();d=F.strict((c/'candidate-descriptor.json').read_bytes())
        for change in ({'schema':True},{'schema':3},{'extra':'ignored'},
                       {'ab_slot_source':{'kind':'external-ab-slot','member':F.EXTERNAL,'bytes':False,'sha256':'f'*64}},
                       {'github':{**d['github'],'asset':'other.tar'}}):
            bad=dict(d);bad.update(change);(c/'candidate-descriptor.json').write_bytes(F.canonical(bad))
            with self.assertRaises(S.Refused):S.build(c,VERSION)
        (c/'candidate-descriptor.json').write_bytes(F.canonical(d))
        self.rewrite(c,lambda m:m.update({F.EXTERNAL:b' '* (F.META_MAX+1)}))
        with self.assertRaises((S.Refused,ValueError)):S.build(c,VERSION)
        with self.assertRaises(ValueError):F.strict(b'{"schema":1,"schema":1}')
        with self.assertRaises(ValueError):F.check_external(b'{"schema":NaN}')

    def test_rebound_receipt_and_manifest_mismatch_still_refuse(self):
        c=self.clone()
        def alter_receipt(m):
            receipt=F.strict(m[F.RECEIPT]);receipt['source_commit']='f'*40
            m[F.RECEIPT]=F.canonical(receipt)
            external=F.strict(m[F.EXTERNAL]);external['slot_build']={'member':F.RECEIPT,**F.pin(m[F.RECEIPT])}
            m[F.EXTERNAL]=F.canonical(external)
        self.rewrite(c,alter_receipt)
        with self.assertRaisesRegex(S.Refused,'another commit'):S.build(c,VERSION)
        c=self.clone()
        def alter_manifest(m):
            manifest=F.strict(m['release-manifest.json']);manifest['extra']='unrecognized'
            m['release-manifest.json']=F.canonical(manifest)
        self.rewrite(c,alter_manifest)
        with self.assertRaisesRegex(S.Refused,'manifest fields'):S.build(c,VERSION)

    def test_exact_inventory_and_determinism_and_format1_unchanged(self):
        desc=F.strict((self.candidate/'candidate-descriptor.json').read_bytes())
        with tarfile.open(self.candidate/desc['github']['asset']) as tar:
            names=tar.getnames();manifest=F.strict(tar.extractfile('release-manifest.json').read())
            external=F.check_external(tar.extractfile(F.EXTERNAL).read())
        self.assertEqual(manifest['schema'],2)
        self.assertFalse(any(n.startswith('image/ab-slot/') for n in names))
        self.assertEqual(names.count(F.EXTERNAL),1)
        self.assertEqual(set(external['slot_files']),set(F.FILES))
        self.assertEqual(set(manifest['files'])|{'release-manifest.json','SHA256SUMS'},set(names))
        other=self.tmp/'repeat';T.MC.make(self.work,other,T.TAG,REPO,T.COMMIT,installer_format=2)
        for name in (desc['github']['asset'],'candidate-descriptor.json',desc['github']['asset'][:-4]+'.release.json'):
            self.assertEqual((other/name).read_bytes(),(self.candidate/name).read_bytes())
        statement=S.build(self.candidate,VERSION);old=S.build(self.legacy,VERSION)
        self.assertEqual(statement['schema'],2);self.assertEqual(old['schema'],1)
        self.assertEqual(statement['ab1'],old['ab1'])
        self.assertEqual(statement['kernel_release'],desc['kernel_release']+'-ab1')
        new_channel=C.build(C.candidate_slot(self.candidate),VERSION,'https://github.com/ril3y/lumenos/releases/download/'+T.TAG+'/')
        old_channel=C.build(C.candidate_slot(self.legacy),VERSION,'https://github.com/ril3y/lumenos/releases/download/'+T.TAG+'/')
        self.assertEqual(new_channel,old_channel)

    def test_old_export_path_refuses_schema2_and_explicit_mismatch(self):
        with self.assertRaises(ValueError):
            T.PKG.package(self.work/'kernel/dist',self.work/'image/dist',self.tmp/'no-slot',installer_format=2,repository=REPO,tag=T.TAG)
        with self.assertRaises((ValueError,subprocess.CalledProcessError)):
            T.MC.make(self.work,self.tmp/'implicit-format1',T.TAG,REPO,T.COMMIT)
        self.assertFalse((self.tmp/'implicit-format1').exists())
        with self.assertRaises(ValueError):
            T.MC.make(self.work,self.tmp/'without-slot',T.TAG,REPO,T.COMMIT,with_slot=False,installer_format=2)

    def test_changed_missing_symlink_and_hardlink_flat_refuse(self):
        for mutation in ('changed','missing','symlink','hardlink'):
            with self.subTest(mutation=mutation):
                c=self.clone();path=c/'ab-slot/root.img'
                if mutation=='changed':path.write_bytes(path.read_bytes()+b'x')
                elif mutation=='missing':path.unlink()
                elif mutation=='symlink':path.unlink();path.symlink_to(self.candidate/'ab-slot/root.img')
                else:
                    import os
                    os.link(path,c/'alias')
                with self.assertRaises((S.Refused,OSError,ValueError)):S.build(c,VERSION)

    def test_external_identity_and_exact_field_matrix(self):
        edits=[lambda e:e.update(kind='foreign-external-kind'),lambda e:e['release'].update(repository='other/repo'),lambda e:e['release'].update(tag='latest'),
               lambda e:e['release'].update(version='9.1.3'),lambda e:e['release'].update(source_commit='f'*40),
               lambda e:e['release'].update(kernel_release='6.18.60-wrong-ab1'),lambda e:e.update(url='https://evil/'),
               lambda e:e.update(schema=True),lambda e:e['slot_files']['root.img'].update(bytes=True),
               lambda e:e['slot_files'].update(extra={'bytes':1,'sha256':'f'*64}),
               lambda e:e['slot_build'].update(member='outside/receipt')]
        for change in edits:
            with self.subTest(change=change):
                c=self.clone()
                def mutate(m):
                    e=F.strict(m[F.EXTERNAL]);change(e);m[F.EXTERNAL]=F.canonical(e)
                self.rewrite(c,mutate)
                with self.assertRaises((S.Refused,ValueError)):S.build(c,VERSION)

    def test_mixed_inventory_metadata_duplicate_and_unknown_schema_refuse(self):
        edits=[lambda m:m.update({'image/ab-slot/Image':b'wrong'}),lambda m:m.pop(F.EXTERNAL),
               lambda m:m.update({F.EXTERNAL:m[F.EXTERNAL].replace(b'"schema": 1',b'"schema": 1, "schema": 1')}),
               lambda m:m.update({'image/extra':b'fake'})]
        for index,change in enumerate(edits):
            c=self.clone();self.rewrite(c,change)
            # An unrelated generic image member is allowed by statement inventory,
            # but make-candidate's build binding rejects it; test that separately.
            if index==3:
                d=F.strict((c/'candidate-descriptor.json').read_bytes())
                release={'schema':2,'repository':REPO,'tag':T.TAG,'release_manifest_sha256':d['release_manifest_sha256']}
                _,layout=T.MC.check_image(self.work/'image/dist',T.COMMIT)
                with self.assertRaisesRegex(ValueError,'mixed or stale'):
                    T.MC.bind_archive(c/d['github']['asset'],release,self.work/'image/dist',self.work/'kernel/dist',layout,T.COMMIT,(self.work/'ab-slot',self.work/'ab-slot-build.json'),2)
                continue
            with self.assertRaises((S.Refused,ValueError)):S.build(c,VERSION)
        c=self.clone();d=F.strict((c/'candidate-descriptor.json').read_bytes());d['schema']=3;(c/'candidate-descriptor.json').write_bytes(F.canonical(d))
        with self.assertRaises(S.Refused):S.build(c,VERSION)

    def test_owned_signatures_channel_and_offline_full_asset_plan(self):
        c=self.clone();raw=S.canonical(S.build(c,VERSION));(c/'release-statement.json').write_bytes(raw)
        subprocess.run(['ssh-keygen','-Y','sign','-q','-f',str(self.key),'-n','lumenos-release',str(c/'release-statement.json')],check=True)
        notes=c/'notes.json';notes.write_text(json.dumps({'title':'Test','items':['Fixture only']}))
        channel=c/'channel'
        P.prepare(c,VERSION,self.key,channel,notes=notes,signers=self.signers)
        plan=PLAN.plan(c,VERSION,self.signers,channel)
        self.assertFalse(plan['publication_available'])
        self.assertEqual(set(plan['assets']),{F.strict((c/'candidate-descriptor.json').read_bytes())['github']['asset'],
            'lumenos-mirror-'+T.TAG+'.release.json','candidate-descriptor.json','ab-slot-descriptor.json',
            'release-statement.json','release-statement.json.sig',*F.FILES,'image-stable.json','image-stable.json.sig'})
        self.assertEqual(plan['upload_bytes'],sum(r['bytes'] for r in plan['assets'].values()))
        (c/'release-statement.json').write_bytes(raw+b' ')
        with self.assertRaises(ValueError):PLAN.plan(c,VERSION,self.signers,channel)

    def test_publication_hard_refuses_before_any_external_tool(self):
        c=self.clone();tools=self.tmp/'fake-tools';tools.mkdir(exist_ok=True);marker=tools/'called'
        for name in ('gh','curl'):
            p=tools/name;p.write_text('#!/bin/sh\ntouch "'+str(marker)+'"\nexit 99\n');p.chmod(0o755)
        import os
        result=subprocess.run(['bash',str(ROOT/'image/publish-candidate.sh'),str(c),'NOTES'],env={**os.environ,'PATH':str(tools)+':'+os.environ['PATH']},capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0);self.assertIn('installer bridge',result.stderr)
        self.assertFalse(marker.exists())
        self.assertEqual(F.strict((c/'candidate-descriptor.json').read_bytes())['github']['published'],False)
