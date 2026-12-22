"""Owner/control proposal tests: injected PAM/writer, never real PAM/root writes."""
import importlib.util
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location('owner_contract',ROOT/'services/lumenos-control/owner_contract.py')
M=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(M)
ORIGIN='https://mirror.local:8443'


class Pam:
    def __init__(self): self.generation=1;self.allowed=True;self.calls=0
    def authenticate(self,user,password):
        self.calls+=1
        return password=='synthetic-password' and self.allowed
    def account_epoch(self): return self.generation if self.allowed else None


class Owner(unittest.TestCase):
    def setUp(self):
        self.now=0.;self.pam=Pam();self.writes=[]
        self.control=M.OwnerContract(clock=lambda:self.now,pam=self.pam,
                                     writer=lambda op,payload:self.writes.append((op,payload)),origin=ORIGIN)
        self.login=self.control.login('mirror','synthetic-password',origin=ORIGIN)

    def fail(self,status,fn):
        with self.assertRaises(M.Refused) as cm:fn()
        self.assertEqual(cm.exception.status,status)

    def args(self):return dict(session=self.login['session'],csrf=self.login['csrf'],origin=ORIGIN)

    def test_pam_identity_is_fixed_and_account_policy_must_allow_it(self):
        self.fail(401,lambda:self.control.login('root','synthetic-password',origin=ORIGIN))
        self.fail(401,lambda:self.control.login('mirror','',origin=ORIGIN))
        self.pam.allowed=False
        self.fail(401,lambda:self.control.login('mirror','synthetic-password',origin=ORIGIN))

    def test_login_rejects_wrong_origin_before_authentication(self):
        before=self.pam.calls
        self.fail(403,lambda:self.control.login('mirror','synthetic-password',origin='http://evil'))
        self.assertEqual(self.pam.calls,before)

    def test_cookie_is_host_only_strict_secure_and_httponly(self):
        cookie=self.control.cookie(self.login['session'])
        for flag in ('__Host-lumenos=', 'Secure','HttpOnly','SameSite=Strict','Path=/'):self.assertIn(flag,cookie)
        self.assertNotIn('Domain=',cookie)

    def test_password_and_raw_session_secrets_are_not_retained(self):
        raw=repr(self.control.__dict__)
        for secret in ('synthetic-password',self.login['session'],self.login['csrf']):self.assertNotIn(secret,raw)

    def test_every_settings_write_needs_csrf_and_exact_origin(self):
        args=self.args();args['csrf']='bad'
        self.fail(403,lambda:self.control.save_settings({'units':'C','idleSleepSec':60},revision=0,**args))
        args=self.args();args['origin']='null'
        self.fail(403,lambda:self.control.save_settings({'units':'C','idleSleepSec':60},revision=0,**args))
        self.assertEqual(self.writes,[])

    def test_setting_revision_prevents_lost_updates(self):
        value={'units':'C','idleSleepSec':60}
        self.assertEqual(self.control.save_settings(value,revision=0,**self.args())['revision'],1)
        self.fail(409,lambda:self.control.save_settings(value,revision=0,**self.args()))
        self.assertEqual(len(self.writes),1)

    def test_settings_writer_cannot_accept_paths_or_unknown_keys(self):
        for value in ({'path':'/etc/shadow'}, {'units':'C','idleSleepSec':True},
                      {'units':'C','idleSleepSec':999999},{'units':'x','idleSleepSec':60}):
            self.fail(400,lambda value=value:self.control.save_settings(value,revision=0,**self.args()))
        self.assertEqual(self.writes,[])

    def test_sensitive_operation_requires_fresh_intent_bound_password_check(self):
        payload={'component':'ui','manifest_sha256':'a'*64}
        cap=self.control.reauthenticate('updates.apply',payload,'synthetic-password',**self.args())
        changed={**payload,'manifest_sha256':'b'*64}
        self.fail(403,lambda:self.control.execute('updates.apply',changed,cap,**self.args()))
        self.control.execute('updates.apply',payload,cap,**self.args())
        self.fail(403,lambda:self.control.execute('updates.apply',payload,cap,**self.args()))
        self.assertEqual(self.writes,[('updates.apply',payload)])

    def test_wrong_password_or_expired_intent_cannot_write(self):
        p={'component':'ui','manifest_sha256':'a'*64}
        self.fail(401,lambda:self.control.reauthenticate('updates.apply',p,'wrong',**self.args()))
        cap=self.control.reauthenticate('updates.apply',p,'synthetic-password',**self.args());self.now+=61
        self.fail(403,lambda:self.control.execute('updates.apply',p,cap,**self.args()))
        self.assertEqual(self.writes,[])

    def test_root_operations_are_named_and_payloads_cannot_choose_programs_or_urls(self):
        for op,payload in [('shell',{'command':'true'}),('files.write',{'path':'/etc/shadow'}),
                           ('updates.apply',{'component':'ui','url':'http://evil'}),
                           ('updates.apply',{'component':'kernel','manifest_sha256':'a'*64}),
                           ('apps.install',{'app_id':'x','archive':'/home/x.tar'})]:
            self.fail(400,lambda op=op,payload=payload:self.control.reauthenticate(op,payload,'synthetic-password',**self.args()))
        self.assertEqual(self.writes,[])

    def test_logout_and_account_password_change_invalidate_sessions_and_intents(self):
        p={'component':'ui','manifest_sha256':'a'*64}
        cap=self.control.reauthenticate('updates.apply',p,'synthetic-password',**self.args())
        self.pam.generation+=1
        self.fail(401,lambda:self.control.execute('updates.apply',p,cap,**self.args()))
        self.assertEqual(self.writes,[])

    def test_idle_and_absolute_expiry_are_monotonic(self):
        self.now=901
        self.fail(401,lambda:self.control.read_settings(self.login['session']))
        login=self.control.login('mirror','synthetic-password',origin=ORIGIN)
        for n in range(1,34):
            self.now=901+n*880
            if n<33:self.control.read_settings(login['session'])
        self.fail(401,lambda:self.control.read_settings(login['session']))

    def test_owner_session_and_agent_token_are_separate_realms(self):
        self.fail(401,lambda:self.control.read_settings('agent-bearer-token'))
        self.fail(401,lambda:self.control.read_settings('a'*43))

    def test_failed_writer_does_not_report_saved_or_increment_revision(self):
        def broken(op,payload):raise OSError('synthetic disk full')
        self.control.writer=broken
        self.fail(503,lambda:self.control.save_settings({'units':'C','idleSleepSec':60},revision=0,**self.args()))
        self.assertEqual(self.control.revision,0)
        self.assertEqual(self.control.read_settings(self.login['session'])['settings']['units'],'F')

    def test_logout_invalidates_cookie(self):
        self.control.logout(**self.args())
        self.fail(401,lambda:self.control.read_settings(self.login['session']))

    def test_expired_sessions_are_pruned_before_new_logins(self):
        for _ in range(20):
            self.now+=901
            self.control.login('mirror','synthetic-password',origin=ORIGIN)
        self.assertEqual(len(self.control.sessions),1)

    def test_pam_helper_failure_never_creates_a_session_or_exposes_its_error(self):
        def unavailable(user,password):raise OSError('private helper diagnostic')
        self.pam.authenticate=unavailable;before=len(self.control.sessions)
        self.fail(503,lambda:self.control.login('mirror','synthetic-password',origin=ORIGIN))
        self.assertEqual(len(self.control.sessions),before)


if __name__=='__main__':unittest.main()
