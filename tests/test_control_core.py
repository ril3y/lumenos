"""Transport-neutral live policy: no network, PAM, renderer or device needed."""
import ast
import importlib.util
from pathlib import Path
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
PATH=ROOT/'services/lumenos-control/contract.py'
spec=importlib.util.spec_from_file_location('live_control_contract',PATH);C=importlib.util.module_from_spec(spec);spec.loader.exec_module(C)
class Core(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.now=100.;self.core=C.DisplayCore(Path(self.temp.name),clock=lambda:self.now,utc=lambda:2000000000.)
        self.writer=self.core.tokens.create('writer',['cards:write','state:read'],None,self.core.utc())
    def tearDown(self):self.core.close();self.temp.cleanup()
    def message(self,**patch):return {'schema':1,'id':'sample','type':'text','content':{'body':'Synthetic'},**patch}
    def refused(self,status,call):
        with self.assertRaises(C.Refused)as cm:call()
        self.assertEqual(cm.exception.status,status)
    def test_no_transport_can_supply_its_own_scopes_or_unregistered_identity(self):
        for identity in (None,'invented',{'id':self.writer['id'],'scopes':['cards:write']}):
            self.refused(401,lambda:self.core.action(identity,'request','show',self.message()))
        reader=self.core.tokens.create('reader',['state:read'],None,self.core.utc())
        self.refused(403,lambda:self.core.action(reader['id'],'request','show',self.message()))
    def test_fake_https_voice_and_owner_approved_bond_use_identical_policy(self):
        # These are synthetic authenticated mappings, not a BLE pairing implementation.
        adapters={'https':self.core.authenticate_key(self.writer['key']),'voice':self.writer['id'],'approved-bond':self.writer['id']}
        first=None
        for transport,grant in adapters.items():
            result=self.core.action(grant,'same-request','show',self.message())
            if first is None:first=result
            self.assertEqual(result,first,transport)
        self.assertEqual(first['placement'],'card')
        self.now+=6;self.assertLess(self.core.frame(self.core.kiosk_principal)['entries'][0]['remaining_ms'],120000)
    def test_revocation_blocks_cached_replies_on_every_adapter(self):
        self.core.action(self.writer['id'],'request','show',self.message())
        self.core.revoke(self.core.owner_principal,self.writer['id'])
        self.refused(401,lambda:self.core.action(self.writer['id'],'request','show',self.message()))
        self.refused(401,lambda:self.core.state(self.writer['id']))
        self.assertEqual(self.core.frame(self.core.kiosk_principal)['entries'],[])
    def test_rate_is_shared_by_grant_not_reset_by_transport_switch(self):
        for _ in range(30):self.core.state(self.writer['id'])
        self.refused(429,lambda:self.core.action(self.writer['id'],'request','show',self.message()))
        self.now+=61;self.core.action(self.writer['id'],'request','show',self.message())
    def test_local_surface_authority_cannot_be_forged_by_an_agent(self):
        self.core.action(self.writer['id'],'request','show',self.message())
        for principal in (None,object(),self.writer['id']):
            self.refused(403,lambda:self.core.frame(principal))
            self.refused(403,lambda:self.core.dismiss(principal,self.writer['id'],'sample',1))
        self.core.dismiss(self.core.kiosk_principal,self.writer['id'],'sample',1)
        self.assertEqual(self.core.frame(self.core.kiosk_principal)['entries'],[])
    def test_validation_placement_and_ownership_stay_in_the_core(self):
        self.refused(400,lambda:self.core.action(self.writer['id'],'invalid','show',self.message(placement={'x':0})))
        self.core.action(self.writer['id'],'request','show',self.message())
        other=self.core.tokens.create('other',['cards:write'],None,self.core.utc())
        self.core.delete(other['id'],'sample')
        self.assertEqual(len(self.core.frame(self.core.kiosk_principal)['entries']),1)
    def test_contract_imports_no_transport(self):
        forbidden={'aiohttp','http','socket','ssl','subprocess'}
        for node in ast.walk(ast.parse(PATH.read_text())):
            if isinstance(node,ast.Import):self.assertFalse({x.name.split('.')[0]for x in node.names}&forbidden)
            if isinstance(node,ast.ImportFrom):self.assertNotIn((node.module or '').split('.')[0],forbidden)

    def test_transport_grant_is_not_owner_administration_authority(self):
        for principal in (None,object(),self.writer['id']):
            self.refused(403,lambda:self.core.create_key(principal,'forged',['cards:write'],None))
            self.refused(403,lambda:self.core.revoke(principal,self.writer['id']))
            self.refused(403,lambda:self.core.save_settings(principal,{'units':'C','idleSleepSec':60},0))

    def test_direct_transport_refusal_is_audited_in_the_core(self):
        self.refused(401,lambda:self.core.action('invented','request','show',self.message()))
        rows=self.core.tokens.db.execute('SELECT event FROM audit').fetchall()
        self.assertIn(('refused.grant_invalid_or_expired',),rows)
