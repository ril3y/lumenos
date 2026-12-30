"""Deterministic build-side artifacts and signed-channel publication closure checks."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import test_os_channel as C
import test_os_release as P

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('make_delta_test',ROOT/'scripts/make-os-delta.py')
G=importlib.util.module_from_spec(spec);spec.loader.exec_module(G)


@unittest.skipUnless(shutil.which('cc'),'host C compiler required for build-side matcher')
class Tooling(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        self.scanner=self.root/'scanner'
        subprocess.run(['cc','-O2','-Wall','-Wextra','-Werror',str(ROOT/'scripts/bench/gear-cdc.c'),'-o',str(self.scanner)],check=True)
        self.seed=self.root/'old';self.target=self.root/'new'
        self.seed.write_bytes(bytes(range(256))*4096)
        target=bytearray(self.seed.read_bytes());target[40000:40020]=b'changed-root-bytes!!!'
        self.target.write_bytes(target)

    def generate(self,name='delta'):
        out=self.root/name
        G.artifacts(self.seed,self.target,self.scanner,out)
        return out

    def slot(self):
        folder=self.root/'slot';folder.mkdir()
        files={}
        for name in C.MAKE.SLOT_FILES:
            raw=self.target.read_bytes() if name=='root.img' else name.encode()
            (folder/name).write_bytes(raw)
            files[name]={'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}
        slot={'schema':1,'layout':'ab-1','version':'1.1.0','tag':'release-1.1.0','files':files}
        (folder/'slot.json').write_text(json.dumps(slot))
        return folder,files

    def test_two_independent_generations_are_byte_identical_and_admitted_by_device(self):
        a,b=self.generate('a'),self.generate('b')
        self.assertEqual({p.name:p.read_bytes() for p in a.iterdir()}, {p.name:p.read_bytes() for p in b.iterdir()})
        slot,pins=self.slot()
        channel,raw=C.MAKE.build(slot,'1.1.0',C.BASE,delta_dirs=[a])
        parsed=C.MAKE.S.parse_channel(C.MAKE.serialize(channel),'ab-1')
        self.assertEqual(parsed['delta'],channel['delta'])
        self.assertEqual(len(C.MAKE.validate_delta_files(channel['delta'],a,pins['root.img'])),2)
        # A channel without the extension remains accepted, unchanged schema.
        old={k:v for k,v in channel.items() if k!='delta'}
        self.assertNotIn('delta',C.MAKE.S.parse_channel(C.MAKE.serialize(old),'ab-1'))

    def test_cli_output_publishes_only_the_exact_signed_references(self):
        delta=self.generate();slot,pins=self.slot();out=self.root/'channel'
        self.assertEqual(C.MAKE.main(['--slot',str(slot),'--version','1.1.0','--base-url',C.BASE,
                                     '--delta-dir',str(delta),'--out',str(out)]),0)
        channel=json.loads((out/'image-stable.json').read_bytes())
        refs=C.MAKE.validate_delta_files(channel['delta'],out,pins['root.img'])
        self.assertEqual(set(p.name for p in out.iterdir()),{'image-stable.json','slot.json',*refs})
        with self.assertRaises(FileExistsError):G.artifacts(self.seed,self.target,self.scanner,delta)

    def test_relative_scanner_cli_uses_the_explicit_local_executable(self):
        result=subprocess.run(['python3','-I',str(ROOT/'scripts/make-os-delta.py'),
             '--seed',str(self.seed),'--target',str(self.target),'--scanner','./scanner','--out','relative'],
             cwd=self.root,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue((self.root/'relative/delta.json').is_file())

    def test_unpinned_tampered_or_wrong_target_artifacts_are_refused(self):
        delta=self.generate();slot,pins=self.slot()
        value=json.loads((delta/'delta.json').read_bytes())
        pack=delta/value['bases'][0]['pack']['file'];pack.write_bytes(pack.read_bytes()+b'x')
        with self.assertRaises(C.MAKE.U.UpdateError):C.MAKE.build(slot,'1.1.0',C.BASE,delta_dirs=[delta])
        delta=self.generate('other')
        wrong={**pins['root.img'],'sha256':'0'*64}
        with self.assertRaises(C.MAKE.U.UpdateError):C.MAKE.delta_artifacts([delta],wrong)

    def test_signed_prepare_check_requires_exact_optional_inventory_and_bytes(self):
        delta=self.generate();slot,pins=self.slot()
        channel,raw=C.MAKE.build(slot,'1.1.0',C.BASE,delta_dirs=[delta])
        # Real signature; candidate_slot is the independent archive admission seam.
        key=self.root/'key'
        subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
        signers=self.root/'signers';signers.write_text('lumenos-release namespaces="lumenos-os-update" '+(self.root/'key.pub').read_text())
        work=self.root/'candidate';work.mkdir()
        (work/'candidate-descriptor.json').write_text(json.dumps({'github':{'repository':'example/project','tag':channel['tag']}}))
        channel['base_url']='https://github.com/example/project/releases/download/'+channel['tag']+'/'
        channel['slot']['url']=channel['base_url']+'slot.json'
        out=self.root/'signed';out.mkdir()
        (out/'slot.json').write_bytes(raw)
        path=out/'image-stable.json';path.write_bytes(C.MAKE.serialize(channel))
        subprocess.run(['ssh-keygen','-Y','sign','-q','-f',str(key),'-n','lumenos-os-update',str(path)],check=True)
        for row in channel['delta']['bases']:
            for kind in ('recipe','pack'):shutil.copyfile(delta/row[kind]['file'],out/row[kind]['file'])
        tool=P.P.load('delta_check_tool','scripts/make-os-channel.py')
        with mock.patch.object(P.P,'load',return_value=tool),mock.patch.object(tool,'candidate_slot',return_value=slot):
            self.assertEqual(P.P.check_dir(out,work,signers),'image-stable.json')
            extra=out/'unlisted';extra.write_bytes(b'x')
            with self.assertRaisesRegex(ValueError,'unlisted'):P.P.check_dir(out,work,signers)
            extra.unlink()
            pack=out/channel['delta']['bases'][0]['pack']['file'];pack.write_bytes(b'corrupt')
            with self.assertRaises(tool.U.UpdateError):P.P.check_dir(out,work,signers)
