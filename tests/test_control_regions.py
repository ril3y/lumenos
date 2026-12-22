"""Regions-v2 owner policy, synthetic grants and clock only."""
import importlib.util,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
s=importlib.util.spec_from_file_location('regions_core',ROOT/'services/lumenos-control/contract.py');C=importlib.util.module_from_spec(s);s.loader.exec_module(C)
class Regions(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.now=100.;self.core=C.DisplayCore(Path(self.tmp.name),clock=lambda:self.now,utc=lambda:2000000000.)
  self.a=self.core.create_key(self.core.owner_principal,'a',['cards:write','state:read'],None)['id'];self.b=self.core.create_key(self.core.owner_principal,'b',['cards:write'],None)['id']
 def tearDown(self):self.core.close();self.tmp.cleanup()
 def show(self,client,id,placement='card',**extra):
  return self.core.action(client,id,'show',{'schema':1,'id':id,'type':'text','placement':placement,'content':{'body':id},**extra})
 def ids(self):return[r['message']['id']for r in self.core.frame(self.core.kiosk_principal)['entries']]
 def test_new_foreground_retires_even_other_publishers_without_resurrection(self):
  self.show(self.a,'one');self.show(self.b,'two','stage');self.assertEqual(self.ids(),['two'])
  self.assertEqual(self.core.tokens.db.execute("SELECT subject FROM audit WHERE event='display.retire'").fetchall(),[(self.a+'/one',)])
  self.show(self.a,'one');self.assertEqual(self.ids(),['two']) # idempotent retry
  self.core.delete(self.b,'two');self.assertEqual(self.ids(),[])
  self.show(self.a,'three','half');self.assertEqual(self.core.frame(self.core.kiosk_principal)['entries'][0]['message']['placement'],'card')
  self.now+=121;self.assertEqual(self.ids(),[])
 def test_toasts_have_separate_three_entry_bound_and_never_restore_foreground(self):
  self.show(self.a,'main')
  for i in range(4):self.show(self.b,'toast'+str(i),'toast')
  self.assertEqual(self.ids(),['main','toast1','toast2','toast3'])
  self.core.action(self.b,'clear','clear',{});self.assertEqual(self.ids(),['main'])
 def test_audit_failure_restores_previous_foreground(self):
  self.show(self.a,'previous');old=self.core.tokens.audit
  def fail(*args):
   if args[1]=='display.show':raise OSError('synthetic audit failure')
   return old(*args)
  self.core.tokens.audit=fail
  with self.assertRaises(OSError):self.show(self.b,'candidate')
  self.core.tokens.audit=old;self.assertEqual(self.ids(),['previous'])
  self.assertEqual(self.core.tokens.db.execute("SELECT COUNT(*) FROM audit WHERE event='display.retire'").fetchone()[0],0)
 def test_layout_only_advertised_for_fresh_matching_renderer(self):
  self.assertNotIn('layout',self.core.state(self.a)['capabilities'])
  self.core.touch_surface(self.core.kiosk_principal,layout='regions-v2')
  self.assertEqual(self.core.state(self.a)['capabilities']['layout'],'regions-v2')
  self.now+=6;self.assertNotIn('layout',self.core.state(self.a)['capabilities'])

 def test_idempotency_after_one_hour_is_a_new_request(self):
  self.show(self.a,'one',ttl_s=3600);self.now+=100;self.show(self.b,'two',ttl_s=3600)
  self.now+=3501;self.assertEqual(self.ids(),['two'])
  self.show(self.a,'one',ttl_s=3600);self.assertEqual(self.ids(),['one'])
