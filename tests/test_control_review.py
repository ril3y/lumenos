"""Regression cases from Claude's independent control review. Synthetic only."""
import asyncio
import importlib.util
from pathlib import Path
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
S=ROOT/'services/lumenos-control/server'
spec=importlib.util.spec_from_file_location('review_runtime',S/'runtime.py');R=importlib.util.module_from_spec(spec);spec.loader.exec_module(R)
class Auth:
    calls=0
    async def check(self,password=None):
        self.calls+=1
        return 'account'if password=='correct'or password is None else None
class Review(unittest.IsolatedAsyncioTestCase):
    async def test_peer_failures_do_not_exhaust_another_peers_budget(self):
        with tempfile.TemporaryDirectory()as folder:
            delays=[]
            async def sleep(n):delays.append(n)
            auth=Auth();core=R.Control(Path(folder),auth=auth,utc=lambda:2000000000.,sleep=sleep)
            try:
                for _ in range(4):
                    with self.assertRaises(R.Refused):await core.password('wrong',peer='peer-one')
                before=auth.calls
                with self.assertRaises(R.Refused)as cm:await core.password('wrong',peer='peer-one')
                self.assertEqual(cm.exception.status,429);self.assertEqual(auth.calls,before)
                self.assertEqual(await core.password('correct',peer='peer-two'),'account')
                self.assertTrue(delays);self.assertLessEqual(max(delays),2)
            finally:core.close()
    async def test_clock_degrades_without_constructor_crash_or_new_auth(self):
        with tempfile.TemporaryDirectory()as folder:
            now=[0.];auth=Auth();core=R.Control(Path(folder),auth=auth,utc=lambda:now[0])
            try:
                self.assertFalse(core.clock_ready())
                self.assertEqual(core.frame(core.kiosk_principal)['entries'],[])
                with self.assertRaises(R.Refused):await core.password('correct',peer='owner')
                self.assertEqual(auth.calls,0)
                now[0]=2000000000.;self.assertTrue(core.clock_ready())
                self.assertEqual(await core.password('correct',peer='owner'),'account')
                now[0]-=100;self.assertFalse(core.clock_ready())
                core.close();core=R.Control(Path(folder),auth=auth,utc=lambda:now[0])
                self.assertFalse(core.clock_ready())
                now[0]+=100;self.assertTrue(core.clock_ready())
            finally:core.close()
    async def test_unavailable_content_refuses_before_publication(self):
        with tempfile.TemporaryDirectory()as folder:
            core=R.Control(Path(folder),auth=Auth(),utc=lambda:2000000000.)
            try:
                key=core.create_key(core.owner_principal,'sample',['cards:write'],None)
                for typ,content in [('image',{'asset_id':'sample'}),('gallery',{'images':[{'asset_id':'sample'}]}),('media',{'asset_id':'sample'}),('audio',{'sound_id':'sample'})]:
                    with self.assertRaises(R.Refused)as cm:core.action(key['id'],typ,'show',{'schema':1,'id':typ,'type':typ,'content':content})
                    self.assertEqual(cm.exception.status,422)
                self.assertEqual(core.frame(core.kiosk_principal)['entries'],[])
            finally:core.close()
    async def test_peer_rotation_cannot_consume_or_reset_a_grant_budget(self):
        with tempfile.TemporaryDirectory()as folder:
            # Disk/fsync latency must not refill tokens in this budget-isolation test.
            core=R.Control(Path(folder),auth=Auth(),clock=lambda:1000.,utc=lambda:2000000000.)
            try:
                key=core.create_key(core.owner_principal,'sample',['state:read'],None)
                for _ in range(30):core.state(key['id'])
                for i in range(3000):core.rate_peer('requests','fd00::'+str(i),120,60)
                self.assertLessEqual(len(core.peer_buckets['requests']),256)
                with self.assertRaises(R.Refused)as cm:core.state(key['id'])
                self.assertEqual(cm.exception.status,429)
                fresh=core.create_key(core.owner_principal,'fresh',['state:read'],None)
                self.assertIsInstance(core.state(fresh['id']),dict)
            finally:core.close()
    async def test_network_configuration_rejects_unsupported_ranges_explicitly(self):
        for value in ['100.64.0.0/10','2001:db8::/32','0.0.0.0/0']:
            with self.assertRaises(R.Refused):R.validate_networks([value])
        self.assertTrue(R.validate_networks(['192.168.1.0/24','fd12::/64']))
    async def test_documented_clock_recovery_revokes_keys_and_preserves_private_backup(self):
        import re,subprocess,sys,sqlite3,os
        text=(S/'README.md').read_text()
        [script]=re.findall(r"<<'PY'\n(.*?)\nPY",text,re.S)
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);core=R.Control(root,auth=Auth(),utc=lambda:2000000000.)
            core.create_key(core.owner_principal,'old',['state:read'],None)
            with core.tokens.db:core.tokens.db.execute('INSERT OR REPLACE INTO metadata VALUES(1,?)',(9000000000.,))
            core.close()
            self.assertEqual(script.count("Path('/var/lib/lumenos-control')"),1)
            script=script.replace("Path('/var/lib/lumenos-control')",'Path('+repr(str(root))+')')
            subprocess.run([sys.executable,'-I','-'],input=script,text=True,check=True,capture_output=True,timeout=5)
            with sqlite3.connect(root/'control.sqlite')as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM keys').fetchone()[0],0)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM metadata').fetchone()[0],0)
            [backup]=root.glob('control.sqlite.clock-recovery-*')
            self.assertEqual(backup.stat().st_mode&0o777,0o600)
            with sqlite3.connect(backup)as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM keys').fetchone()[0],1)
    async def test_valid_owner_skips_anonymous_soft_failure_delay(self):
        with tempfile.TemporaryDirectory()as folder:
            async def forbidden_delay(_):raise AssertionError('owner was delayed by anonymous failures')
            core=R.Control(Path(folder),auth=Auth(),utc=lambda:2000000000.,sleep=forbidden_delay)
            try:
                core.login_failures=8;core.login_last_failure=core.clock()
                self.assertEqual(await core.password('correct',peer='owner',owner=True),'account')
            finally:core.close()

    async def test_helper_unavailability_refunds_only_the_password_attempt(self):
        class Intermittent:
            error=None
            async def check(self,password=None):
                if self.error:raise self.error
                return 'account'if password=='correct'else None
        with tempfile.TemporaryDirectory()as folder:
            auth=Intermittent();core=R.Control(Path(folder),auth=auth,utc=lambda:2000000000.,clock=lambda:100.)
            try:
                for owner in [False,True]:
                    peer=str(owner)
                    for error in [TimeoutError(),R.Refused(503,'authentication_unavailable')]:
                        auth.error=error
                        for _ in range(10):
                            with self.assertRaises(R.Refused)as cm:await core.password('correct',peer=peer,owner=owner)
                            self.assertEqual(cm.exception.status,503)
                    auth.error=None
                    self.assertEqual(await core.password('correct',peer=peer,owner=owner),'account')
                self.assertEqual(core.login_failures,0)
                for _ in range(4):
                    with self.assertRaises(R.Refused)as cm:await core.password('wrong',peer='bad')
                    self.assertEqual(cm.exception.status,401)
                with self.assertRaises(R.Refused)as cm:await core.password('correct',peer='bad')
                self.assertEqual(cm.exception.status,429)
            finally:core.close()
