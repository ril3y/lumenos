"""Upgrade preflight is stdlib-only, read-only and uses runtime's config policy."""
import importlib.util,json,os,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
spec=importlib.util.spec_from_file_location('candidate_precheck',BASE/'preinstall-check.py');P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
class Preinstall(unittest.TestCase):
    def test_valid_config_is_readonly_and_bad_network_fails_before_mutation(self):
        with tempfile.TemporaryDirectory(dir=Path.home().resolve())as folder:
            path=Path(folder)/'config.json';data=json.loads((BASE/'control.example.json').read_text());path.write_text(json.dumps(data));path.chmod(0o600)
            before=path.read_bytes();stamp=path.stat()
            result=P.check(path,owner=os.getuid());self.assertTrue(result['ready']);self.assertFalse(result['mutations'])
            self.assertEqual(path.read_bytes(),before);self.assertEqual(path.stat().st_mtime_ns,stamp.st_mtime_ns)
            for net in ['100.64.0.0/10','2001:db8::/32']:
                data['networks']=[net];path.write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError,'unsupported_network_range'):P.check(path,owner=os.getuid())
            data['networks']=['192.168.1.0/24'];data['origin']='https://192.168.1.50:9443';path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,'https_origin_required'):P.check(path,owner=os.getuid())
            data['origin']='https://@192.168.1.50:8443';path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,'https_origin_required'):P.check(path,owner=os.getuid())
    def test_links_and_duplicates_are_not_accepted(self):
        with tempfile.TemporaryDirectory(dir=Path.home().resolve())as folder:
            folder=Path(folder);path=folder/'config.json';path.write_text('{"port":1,"port":2}');path.chmod(0o600)
            with self.assertRaisesRegex(ValueError,'duplicate_config_key'):P.check(path,owner=os.getuid())
            link=folder/'link';link.symlink_to(path)
            with self.assertRaises(OSError):P.check(link,owner=os.getuid())
    def test_cli_boots_without_site_packages_or_aiohttp(self):
        import subprocess,sys
        result=subprocess.run([sys.executable,'-I','-S',str(BASE/'preinstall-check.py'),'--help'],capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,0,result.stderr)
