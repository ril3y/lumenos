"""Settings transactions on a private synthetic root; no owner/device/system files."""
import copy
import os
import stat
import unittest
from unittest.mock import patch
import test_developer_store as F

P,S=F.P,F.S
X=F.module('developer_settings')


class DeveloperSettings(unittest.TestCase):
    setUpClass=classmethod(F.DeveloperStore.setUpClass.__func__)
    setUp=F.DeveloperStore.setUp
    store=F.DeveloperStore.store
    desired=F.DeveloperStore.desired
    def manager(self,guard=None,invalidate=None):
        store=self.store(); self.addCleanup(store.close)
        return X.Settings(P,store,S,guard=guard or (lambda:None),
                          invalidate=invalidate or (lambda names:None))
    def automatic(self,ui=True,os=True):
        return {'ui':{'auto_install':ui,'install_hours':'02-05'},
                'os':{'auto_install':os,'install_hours':'23-04'}}
    def test_missing_is_off_and_read_creates_nothing(self):
        document=self.manager().document()
        self.assertFalse(document['developer']['enabled'])
        self.assertEqual(document['automatic']['revision'],0)
        self.assertFalse(document['automatic']['components']['ui']['auto_install'])
        self.assertFalse(self.folder.exists())
    def test_auto_save_preserves_unrelated_config_and_is_private_idempotent(self):
        self.folder.mkdir(mode=0o700)
        config=self.folder/'update.conf'
        config.write_text('# owner comment\nUI_CHANNEL_URL=https://stable.example/ui.json\nINSTALL_HOURS=02-05\n')
        config.chmod(0o644)
        manager=self.manager(); desired=self.automatic()
        result=manager.save_automatic(desired,0)
        self.assertEqual(result['automatic'],{'revision':1,'components':desired})
        self.assertIn('# owner comment\n',config.read_text())
        self.assertIn('UI_CHANNEL_URL=https://stable.example/ui.json\n',config.read_text())
        self.assertEqual(stat.S_IMODE(config.stat().st_mode),0o600)
        before=config.stat().st_ino
        manager.save_automatic(desired,1)
        self.assertEqual(config.stat().st_ino,before)
        with self.assertRaisesRegex(X.SettingsError,'revision conflict'):manager.save_automatic(self.automatic(False),0)
    def test_enable_and_disable_clear_only_affected_consent_and_show_root_fingerprints(self):
        changed=[];manager=self.manager(invalidate=changed.append)
        manager.save_automatic(self.automatic(),0)
        result=manager.save_developer(self.desired(),0)
        self.assertFalse(result['automatic']['components']['ui']['auto_install'])
        self.assertTrue(result['automatic']['components']['os']['auto_install'])
        self.assertEqual(changed,[('ui',)])
        self.assertEqual(result['fingerprints']['ui']['key'],P.public_key(self.key).fingerprint)
        self.assertEqual(result['fingerprints']['ui']['ca'],self.ca_sha)
        result=manager.save_developer(self.desired(False),1)
        self.assertFalse(result['developer']['enabled'])
        self.assertIsNotNone(result['developer']['components']['ui'])
        self.assertTrue(result['automatic']['components']['os']['auto_install'])
        self.assertEqual(changed,[('ui',),('ui',)])
    def test_malformed_or_conflicting_developer_change_does_not_clear_consent(self):
        manager=self.manager();manager.save_automatic(self.automatic(),0)
        before=(self.folder/'update.conf').read_bytes()
        bad=self.desired();bad['components']['ui']['url']='http://dev.example/unsigned'
        with self.assertRaises(P.PolicyError):manager.save_developer(bad,0)
        with self.assertRaisesRegex(X.SettingsError,'revision conflict'):manager.save_developer(self.desired(),7)
        self.assertEqual((self.folder/'update.conf').read_bytes(),before)
        self.assertFalse(self.path.exists())
    def test_live_busy_guard_happens_before_any_mutation(self):
        calls=[]
        def busy():calls.append('guard');raise X.SettingsError('live trial is pending')
        manager=self.manager(guard=busy)
        for call in (lambda:manager.save_developer(self.desired(),0),lambda:manager.save_automatic(self.automatic(),0)):
            with self.assertRaisesRegex(X.SettingsError,'trial'):call()
        self.assertEqual(calls,['guard','guard']);self.assertFalse(self.folder.exists())
    def test_developer_selected_component_cannot_opt_into_automatic_install(self):
        manager=self.manager();manager.save_developer(self.desired(),0)
        with self.assertRaisesRegex(X.SettingsError,'manual'):manager.save_automatic(self.automatic(),0)
        result=manager.save_automatic(self.automatic(False,True),0)
        self.assertTrue(result['automatic']['components']['os']['auto_install'])
    def test_failure_after_consent_clear_is_conservative_and_source_never_changes(self):
        def failed(names):raise OSError('injected invalidation failure')
        manager=self.manager(invalidate=failed);manager.save_automatic(self.automatic(),0)
        with self.assertRaises(OSError):manager.save_developer(self.desired(),0)
        result=manager.document()
        self.assertFalse(result['automatic']['components']['ui']['auto_install'])
        self.assertTrue(result['automatic']['components']['os']['auto_install'])
        self.assertFalse(self.path.exists())
    def test_invalid_auto_fields_hours_booleans_and_ambiguous_config_refuse(self):
        manager=self.manager()
        for bad in ({}, {'ui':{}}, self.automatic()|{'extra':None}):
            with self.assertRaises(P.PolicyError):manager.save_automatic(bad,0)
        for field,value in (('auto_install',1),('auto_install','true'),('install_hours','24-05'),('install_hours','2-5')):
            bad=copy.deepcopy(self.automatic());bad['ui'][field]=value
            with self.assertRaises((X.SettingsError,P.PolicyError)):manager.save_automatic(bad,0)
        self.folder.mkdir(mode=0o700)
        config=self.folder/'update.conf';config.write_text('UI_AUTO_INSTALL=0\nUI_AUTO_INSTALL=1\n');config.chmod(0o644)
        with self.assertRaisesRegex(X.SettingsError,'duplicate'):manager.document()
    def test_linked_public_config_is_not_adopted(self):
        self.folder.mkdir(mode=0o700)
        victim=self.root/'victim';victim.write_bytes(b'UI_AUTO_INSTALL=1\n');victim.chmod(0o644)
        config=self.folder/'update.conf';config.symlink_to(victim)
        with self.assertRaises(S.StoreError):self.manager().save_automatic(self.automatic(),0)
        self.assertEqual(victim.read_bytes(),b'UI_AUTO_INSTALL=1\n')
