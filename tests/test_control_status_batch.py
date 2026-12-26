"""Batch status keeps unit identity/alias checks and never executes a mutation."""
import importlib.util
from pathlib import Path
import unittest
import json
from unittest import mock
BASE=Path(__file__).resolve().parents[1]/'services/lumenos-control/server'
spec=importlib.util.spec_from_file_location('batch_policy',BASE/'service_policy.py');P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
class Batch(unittest.TestCase):
    def test_real_systemd_signal_and_exit_status_forms(self):
        cmd='/usr/bin/python3 -I /opt/lumenos/wakeword/lumenos-wakeword --check'
        for code,status,reason in (('killed','4/ILL','illegal-instruction'),('dumped','4/ILL','illegal-instruction'),
                                  ('killed','9/KILL','runtime-check-failed'),('exited','2','configuration-invalid')):
            with self.subTest(code=code,status=status):
                value=P.wakeword_check({'ExecStartPre':'{ argv[]='+cmd+' ; code='+code+' ; status='+status+' }'})
                self.assertEqual(value,{'state':'failed','reason':reason})
    def test_many_units_use_one_read_command_and_keep_identity(self):
        backend=P.Systemd();calls=[]
        def call(args):
            calls.append(args)
            return '\n\n'.join('Id='+u+'\nNames='+u+'\nLoadState=loaded\nActiveState=inactive\nUnitFileState=disabled'for u in ('lumenos-dim.service','lumenos-presence-cam.service'))+'\n'
        backend.call=call
        rows=backend.status_many(['lumenos-dim.service','lumenos-presence-cam.service'])
        self.assertEqual(set(rows),{'lumenos-dim.service','lumenos-presence-cam.service'})
        self.assertEqual(len(calls),1);self.assertEqual(calls[0][0],'show')
    def test_fixed_check_negative_evidence_is_not_truncated_or_inferred_for_other_commands(self):
        command='{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 -I /opt/lumenos/wakeword/lumenos-wakeword --check ; start_time='+('x'*300)+' ; code=killed ; status=4/ILL }'
        backend=P.Systemd();backend.call=lambda _: 'Names=lumenos-wakeword.service\nExecStartPre='+command
        self.assertEqual(P.wakeword_check(backend.status('lumenos-wakeword.service')),{'state':'failed','reason':'illegal-instruction'})
        for text in (command.replace(' --check',' --other'),command.replace('code=killed ; status=4/ILL','code=exited ; status=0'),command.replace('/opt/lumenos/wakeword/lumenos-wakeword','/some/other-command')):
            self.assertIsNone(P.wakeword_check({'ExecStartPre':text}))

    def test_registered_snapshot_batches_once_and_never_mutates(self):
        registry={p.stem:json.loads(p.read_text())for p in (BASE/'services').glob('*.json')}
        backend=mock.Mock(spec=P.Systemd)
        backend.status_many.return_value={row['unit']:{'LoadState':'loaded','ActiveState':'inactive','UnitFileState':'disabled'}for row in registry.values()}
        backend.command.side_effect=AssertionError('status cannot mutate')
        manager=P.Manager(registry,backend=backend,privacy=mock.Mock(blocked=lambda _:[]))
        manager.gate=lambda _:False;manager.configured=lambda _:True
        rows=manager.dispatch({'op':'snapshot'})
        self.assertEqual({r['id']for r in rows},set(registry));self.assertTrue(all(r['active']=='inactive'for r in rows))
        backend.status_many.assert_called_once();backend.status.assert_not_called();backend.command.assert_not_called()

    def test_missing_duplicate_or_denied_alias_never_maps_to_requested_unit(self):
        backend=P.Systemd()
        for raw in ('Id=other.service\nNames=other.service',
                    'Id=lumenos-dim.service\nNames=lumenos-dim.service lumenos-control.service',
                    'Id=lumenos-dim.service\nId=lumenos-dim.service\nNames=lumenos-dim.service',
                    'Id=lumenos-dim.service\nNames=lumenos-dim.service\n\nId=lumenos-dim.service\nNames=lumenos-dim.service'):
            backend.call=lambda _,raw=raw:raw
            with self.subTest(raw=raw),self.assertRaises(P.ServiceError):backend.status_many(['lumenos-dim.service'])
if __name__=='__main__':unittest.main()
