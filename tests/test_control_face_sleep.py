"""Face schedule drives a bounded, trusted power hint without touching a backlight."""
import asyncio
import copy
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace
import errno

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'services/lumenos-control/server'
sys.path.insert(0,str(BASE))
import runtime as R
spec=importlib.util.spec_from_file_location('tested_face_sleep',BASE/'face_sleep.py')
P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
BOOT='11111111-2222-4333-8444-555555555555'


class Policy(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.mono=100.;self.wall=2000000000.
        self.control=R.Control(self.root,auth=object(),clock=lambda:self.mono,utc=lambda:self.wall,zone=lambda:'UTC')
        self.face=copy.deepcopy(R.CORE.FACE.resolve(None))
        self.face['rules']['sleep'].update(enabled=True,start='22:00',end='06:00',days=[5])
        self.control.stored_face=lambda:(4,copy.deepcopy(self.face))
        self.control.mirror_time=lambda:{'epochS':self.wall,'tz':'UTC','clockValid':True}
        self.local={'day':5,'minute':23*60,'clockValid':True}
        self.presence={'state':'unknown','monoS':self.mono,'generation':'sensor'}
        self.policy=P.FaceSleep(self.control,face=R.CORE.FACE,boot_id=BOOT,presence=lambda:self.presence)
        self.policy.local=lambda _:dict(self.local)

    def tearDown(self):
        self.control.close();self.temp.cleanup()

    def sample(self):
        self.presence['monoS']=self.mono
        value=self.policy.sample()
        self.assertEqual(P.validate(value),value)
        return value

    def test_sleep_is_off_cross_midnight_end_is_exclusive_and_disabled_passes(self):
        self.assertEqual(self.sample()['mode'],'off')
        self.local.update(day=6,minute=5*60)
        self.assertEqual(self.sample()['mode'],'off')
        self.local['minute']=6*60
        self.assertEqual(self.sample()['mode'],'pass')
        self.local.update(day=5,minute=23*60)
        self.face['rules']['sleep']['enabled']=False
        self.assertEqual(self.sample()['mode'],'pass')

    def test_motion_wakes_only_if_opted_in_and_same_event_does_not_extend(self):
        self.presence.update(state='present',eventMonoS=100.)
        self.assertEqual(self.sample()['mode'],'off')
        self.face['rules']['sleep']['wakeOnMotion']=True
        value=self.sample()
        self.assertEqual((value['mode'],value['wake'],value['page']),('full','motion','home'))
        self.mono=159.;self.assertEqual(self.sample()['mode'],'full')
        self.mono=160.;self.assertEqual(self.sample()['mode'],'off')
        self.presence.update(state='unknown',eventMonoS=160.)
        self.assertEqual(self.sample()['mode'],'off')

    def test_rule_edit_recomputes_hold_and_invalid_clock_never_asserts_sleep(self):
        self.face['rules']['sleep']['wakeOnMotion']=True
        self.presence.update(state='present',eventMonoS=100.)
        self.assertEqual(self.sample()['mode'],'full')
        self.mono=120.;self.face['rules']['motion']['holdS']=5
        self.assertEqual(self.sample()['mode'],'off')
        self.local['clockValid']=False
        value=self.sample();self.assertEqual((value['mode'],value['active'],value['why']),('pass',False,'clock'))

    def test_preview_and_agent_card_do_not_override_stored_sleep(self):
        self.control.face_preview={'expires':self.mono+120,'value':self.face,'page':'home','seq':1}
        key=self.control.tokens.create('synthetic',['cards:write'],None,self.control.utc())
        self.control.action(key['id'],'card','show',{'schema':1,'id':'card','type':'text','content':{'body':'An agent message'}})
        self.assertEqual(self.sample()['mode'],'off')

    def test_unrelated_rule_edit_keeps_bounded_hold_while_source_is_unknown(self):
        self.face['rules']['sleep']['wakeOnMotion']=True
        self.presence.update(state='present',eventMonoS=100.)
        self.assertEqual(self.sample()['mode'],'full')
        self.mono=120.;self.presence['state']='unknown'
        self.face['rules']['windows']=[{'page':'home','start':'12:00','end':'13:00','days':[1]}]
        self.assertEqual(self.sample()['mode'],'full')
        self.face['rules']['motion']['holdS']=5
        self.assertEqual(self.sample()['mode'],'off')

    def test_current_hint_expires_without_a_successful_background_publish(self):
        value=self.sample()
        self.policy.published(value)
        self.assertEqual(self.policy.current(),value)
        self.mono+=3.001
        self.assertIsNone(self.policy.current())

    def test_shared_valid_invalid_fixtures_and_manifest(self):
        import hashlib
        root=ROOT/'tests/fixtures/face-sleep'
        listed={}
        for line in (root/'MANIFEST.sha256').read_text().splitlines():
            digest,name=line.split('  ');listed[name]=digest
        self.assertEqual(set(listed),{p.name for p in root.glob('*.json')})
        for name,digest in listed.items():
            raw=(root/name).read_bytes();self.assertEqual(hashlib.sha256(raw).hexdigest(),digest)
            with self.subTest(name=name):
                if name.startswith('valid-'):self.assertEqual(P.validate(json.loads(raw)),json.loads(raw))
                else:
                    with self.assertRaises(ValueError):P.validate(json.loads(raw))
        self.assertEqual(set(P.SCHEMA['required']),P.FIELDS)


class TrustedPresence(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.presence=self.root/'presence';self.health=self.root/'presence-health'
        self.reader=P.Presence(self.presence,self.health,trust_root=self.root,owner=os.getuid(),generation='sensor')

    def tearDown(self):self.temp.cleanup()

    def write(self,last=990.,health=100.):
        self.presence.write_text(f'{last:.3f}\n');self.health.write_text(f'{health:.3f}\n')
        self.presence.chmod(0o644);self.health.chmod(0o644)

    def test_same_wall_event_keeps_monotonic_anchor_across_clock_steps(self):
        self.write()
        first=self.reader.read(1000.,100.)
        self.assertEqual(first['eventMonoS'],90.)
        self.health.write_text('101.000\n')
        self.assertEqual(self.reader.read(5000.,101.)['eventMonoS'],90.)
        self.health.write_text('102.000\n')
        self.assertEqual(self.reader.read(999.,102.)['eventMonoS'],90.)

    def test_stale_future_untrusted_missing_input_is_unknown(self):
        self.write()
        self.assertEqual(self.reader.read(1000.,106.)['state'],'unknown')
        self.assertEqual(self.reader.read(1000.,99.)['state'],'unknown')
        self.write(last=1002.)
        self.assertEqual(self.reader.read(1000.,100.)['state'],'unknown')
        self.write();self.health.chmod(0o666)
        self.assertEqual(self.reader.read(1000.,100.)['state'],'unknown')
        self.health.unlink();self.health.symlink_to(self.presence)
        self.assertEqual(self.reader.read(1000.,100.)['state'],'unknown')


class Publish(unittest.IsolatedAsyncioTestCase):
    async def test_failure_reason_is_bounded_and_consecutive_failures_log_once(self):
        self.assertEqual(P.failure_reason(ValueError('face_sleep_invalid')),'face_sleep_invalid')
        self.assertEqual(P.failure_reason(OSError(errno.ENOSPC,'private-path')),'io_enospc')
        self.assertEqual(P.failure_reason(ValueError('/private/credential-value')),'unexpected')
        writer=mock.Mock();state=SimpleNamespace(sample=mock.Mock(side_effect=ValueError('face_sleep_invalid')),last={})
        control=SimpleNamespace(generation='a'*32,face_sleep=state);calls=0
        async def pause(_):
            nonlocal calls
            calls+=1
            if calls==2:raise asyncio.CancelledError
        with mock.patch.object(P,'AtomicFeed',return_value=writer),mock.patch('builtins.print')as log:
            with self.assertRaises(asyncio.CancelledError):await P.publish(control,sleep=pause)
        log.assert_called_once();self.assertIn('sample/face_sleep_invalid',log.call_args.args[0]);self.assertIsNone(state.last)

    async def test_atomic_publication_cleanup_and_no_poll_dependency(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);control=R.Control(root,auth=object(),utc=lambda:2000000000.)
            path=root/'face-sleep.json';stop=asyncio.Event()
            async def pause(_):
                stop.set();await asyncio.Future()
            try:
                control.face_sleep=P.FaceSleep(control,face=R.CORE.FACE,boot_id=BOOT,presence=lambda:{'state':'unknown','generation':'sensor','monoS':control.clock()})
                task=asyncio.create_task(P.publish(control,path=path,trust_root=root,sleep=pause))
                await asyncio.wait_for(stop.wait(),2)
                value=json.loads(path.read_bytes());self.assertEqual(value['mode'],'pass')
                self.assertEqual(path.stat().st_mode&0o777,0o644)
                self.assertEqual(control.face_sleep.current(),value)
                from aiohttp import ClientSession,UnixConnector,web
                runner=web.AppRunner(R.create_kiosk_app(control,uid=os.getuid()))
                await runner.setup();socket=root/'kiosk.sock'
                try:
                    await web.UnixSite(runner,str(socket)).start()
                    async with ClientSession(connector=UnixConnector(path=str(socket)))as client:
                        async with client.get('http://localhost/display')as response:
                            self.assertEqual(response.status,200)
                            self.assertEqual((await response.json())['face_sleep'],value)
                finally:await runner.cleanup()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):await task
                self.assertFalse(path.exists());self.assertIsNone(control.face_sleep.current())
            finally:control.close()

    async def test_writer_refuses_symlink_parent_and_does_not_touch_outside(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);outside=root/'outside';outside.mkdir();link=root/'link';link.symlink_to(outside)
            writer=P.AtomicFeed(link/'face-sleep.json',trust_root=root,generation='a'*32)
            with self.assertRaises((OSError,ValueError)):writer.write({'generation':'a'*32})
            self.assertEqual(list(outside.iterdir()),[])

    async def test_writer_refuses_fifo_link_and_writable_ancestor(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);target=root/'feed';other=root/'other';other.write_text('unchanged')
            writer=P.AtomicFeed(target,trust_root=root,generation='a'*32)
            for kind in ('fifo','symlink','writable-parent'):
                with self.subTest(kind=kind):
                    if kind=='fifo':os.mkfifo(target)
                    elif kind=='symlink':target.symlink_to(other)
                    else:root.chmod(0o777)
                    try:
                        with self.assertRaises((OSError,ValueError)):writer.write({'generation':'a'*32})
                        self.assertEqual(other.read_text(),'unchanged')
                    finally:
                        root.chmod(0o700)
                        if target.exists()or target.is_symlink():target.unlink()


if __name__=='__main__':unittest.main()
