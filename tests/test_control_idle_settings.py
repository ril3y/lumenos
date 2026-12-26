"""Fixed idle writer: preserve other policy, reject races/untrusted paths, start no service."""
import importlib.util,json,os,tempfile,unittest
from pathlib import Path
from unittest import mock
BASE=Path(__file__).resolve().parents[1]/'services/lumenos-control/server'
spec=importlib.util.spec_from_file_location('idle_policy',BASE/'service_policy.py');P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
class Backend:
    def status(self,_):return {'LoadState':'loaded','ActiveState':'active','SubState':'running','UnitFileState':'enabled'}
    def command(self,*_):raise AssertionError('idle settings must not start/stop a service')
class Idle(unittest.TestCase):
    def test_write_is_atomic_cas_bounded_and_preserves_other_settings(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);file=root/'settings.json';file.write_text(json.dumps({'quietHours':{'enabled':True},'quietWhenDark':False}));file.chmod(0o644)
            registry={p.stem:json.loads(p.read_text())for p in (BASE/'services').glob('*.json')}
            original=P.directory
            def directory(path,owner=0,create=False):
                path=Path(path)
                if path!=root and not path.is_relative_to(root):return original(path,owner,create)
                if create:path.mkdir(mode=0o700,exist_ok=True)
                return os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            with mock.patch.object(P,'directory',directory):
                manager=P.Manager(registry,backend=Backend(),settings=file,state=root/'state',markers=root/'sensors',owner=os.getuid(),privacy=mock.Mock(blocked=lambda _:[]))
                token=manager.dispatch({'op':'display-settings'})['token']
                result=manager.dispatch({'op':'set-idle','seconds':120,'expected':token})
                self.assertEqual(result['idleSleepSec'],120);self.assertEqual(file.stat().st_mode&0o777,0o644)
                self.assertEqual(json.loads(file.read_bytes()),{'quietHours':{'enabled':True},'quietWhenDark':False,'idleSleepSec':120})
                with self.assertRaisesRegex(P.ServiceError,'service_settings_changed'):manager.dispatch({'op':'set-idle','seconds':60,'expected':token})
                for seconds in (True,0,3601,'120'):
                    with self.assertRaises(P.ServiceError):manager.dispatch({'op':'set-idle','seconds':seconds,'expected':result['token']})
                file.chmod(0o600)
                with self.assertRaises(P.ServiceError):manager.dispatch({'op':'set-idle','seconds':60,'expected':result['token']})
                self.assertEqual(file.stat().st_mode&0o777,0o600)
                before=file.read_bytes();other=root/'other';other.write_text('untouched');file.unlink();file.symlink_to(other)
                with self.assertRaises((P.ServiceError,OSError)):manager.dispatch({'op':'set-idle','seconds':60,'expected':result['token']})
                self.assertEqual(other.read_text(),'untouched')
if __name__=='__main__':unittest.main()
