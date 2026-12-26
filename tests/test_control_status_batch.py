"""Batch status keeps unit identity/alias checks and never executes a mutation."""
import importlib.util
from pathlib import Path
import unittest
BASE=Path(__file__).resolve().parents[1]/'services/lumenos-control/server'
spec=importlib.util.spec_from_file_location('batch_policy',BASE/'service_policy.py');P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
class Batch(unittest.TestCase):
    def test_many_units_use_one_read_command_and_keep_identity(self):
        backend=P.Systemd();calls=[]
        def call(args):
            calls.append(args)
            return '\n\n'.join('Id='+u+'\nNames='+u+'\nLoadState=loaded\nActiveState=inactive\nUnitFileState=disabled'for u in ('lumenos-dim.service','lumenos-presence-cam.service'))+'\n'
        backend.call=call
        rows=backend.status_many(['lumenos-dim.service','lumenos-presence-cam.service'])
        self.assertEqual(set(rows),{'lumenos-dim.service','lumenos-presence-cam.service'})
        self.assertEqual(len(calls),1);self.assertEqual(calls[0][0],'show')
    def test_missing_duplicate_or_denied_alias_never_maps_to_requested_unit(self):
        backend=P.Systemd()
        for raw in ('Id=other.service\nNames=other.service',
                    'Id=lumenos-dim.service\nNames=lumenos-dim.service lumenos-control.service',
                    'Id=lumenos-dim.service\nId=lumenos-dim.service\nNames=lumenos-dim.service',
                    'Id=lumenos-dim.service\nNames=lumenos-dim.service\n\nId=lumenos-dim.service\nNames=lumenos-dim.service'):
            backend.call=lambda _,raw=raw:raw
            with self.subTest(raw=raw),self.assertRaises(P.ServiceError):backend.status_many(['lumenos-dim.service'])
if __name__=='__main__':unittest.main()
