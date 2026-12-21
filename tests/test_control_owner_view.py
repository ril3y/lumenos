"""Owner Home summary: owner-only, names publishers by key name, never exposes bodies or key ids."""
import importlib.util,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
s=importlib.util.spec_from_file_location('owner_view_core',ROOT/'services/lumenos-control/contract.py');C=importlib.util.module_from_spec(s);s.loader.exec_module(C)
class OwnerView(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.now=100.;self.core=C.DisplayCore(Path(self.tmp.name),clock=lambda:self.now,utc=lambda:2000000000.)
        self.a=self.core.create_key(self.core.owner_principal,'Hermes',['cards:write','state:read'],None)['id']
    def tearDown(self):self.core.close();self.tmp.cleanup()
    def test_owner_only(self):
        for principal in (self.core.kiosk_principal,object()):
            with self.assertRaises(C.Refused)as e:self.core.owner_view(principal)
            self.assertEqual(e.exception.status,403)
    def test_summary_names_publisher_and_hides_content(self):
        self.core.action(self.a,'k1','show',{'schema':1,'id':'news','type':'text','title':'Headlines','ttl_s':120,'content':{'body':'private body text'}})
        view=self.core.owner_view(self.core.owner_principal)
        self.assertFalse(view['connected']);self.assertIsNone(view['layout'])
        self.assertEqual(view['showing'],[{'publisher':'Hermes','type':'text','title':'Headlines','placement':'card','remaining_s':120}])
        self.assertNotIn('private body text',repr(view));self.assertNotIn(self.a,repr(view))
        self.core.touch_surface(self.core.kiosk_principal,'regions-v2');self.assertEqual(self.core.owner_view(self.core.owner_principal)['layout'],'regions-v2')
        self.now+=121;self.assertEqual(self.core.owner_view(self.core.owner_principal)['showing'],[])
if __name__=='__main__':unittest.main()
