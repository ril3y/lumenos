"""Offline lumenos-control owner-session proposal, NOT a PAM/writer service.

Adapters are trusted fakes in tests. No password database, PAM, file, network,
subprocess, account or device is accessed here. Real helper peer credentials,
durable writes, lock discipline and PAM policy remain implementation work.
"""
import copy
import hashlib
import json
import re
import secrets


class Refused(Exception):
    def __init__(self,status,code):
        super().__init__(code);self.status=status;self.code=code


def need(ok,status,code):
    if not ok:raise Refused(status,code)


def digest(value):return hashlib.sha256(value.encode()).hexdigest()
def canonical(value):return json.dumps(value,sort_keys=True,ensure_ascii=True,separators=(',',':'),allow_nan=False)
def secret(value):return isinstance(value,str) and bool(re.fullmatch(r'[A-Za-z0-9_-]{43}',value))
def pin(value):return isinstance(value,str) and bool(re.fullmatch('[0-9a-f]{64}',value))
def identifier(value):return isinstance(value,str) and bool(re.fullmatch('[A-Za-z0-9_-]{1,64}',value))
def bounded(value,limit):
    if not isinstance(value,str):return False
    try:return len(value.encode())<=limit and not any(ord(c)<32 or 127<=ord(c)<160 for c in value)
    except UnicodeError:return False


def intent_payload(op,payload):
    need(isinstance(payload,dict),400,'operation_payload')
    if op=='updates.apply':
        valid=(set(payload)=={'component','manifest_sha256'} and payload['component']=='ui'
               and pin(payload['manifest_sha256']))
    elif op=='apps.install':
        valid=(set(payload)=={'app_id','catalog_sha256'} and identifier(payload['app_id'])
               and pin(payload['catalog_sha256']))
    elif op=='agents.create':
        scopes=payload.get('scopes')
        valid=(set(payload)=={'name','scopes'} and bounded(payload['name'],64) and bool(payload['name'].strip())
               and isinstance(scopes,list) and bool(scopes) and all(isinstance(s,str) for s in scopes)
               and set(scopes)<={'cards:write','notify:write','state:read','presence:read','requests:read','requests:answer'})
    elif op=='network.apply':
        valid=(set(payload)=={'ssid','security','passphrase'} and bounded(payload['ssid'],32)
               and bool(payload['ssid']) and payload['security'] in ('open','wpa2')
               and bounded(payload['passphrase'],63)
               and ((payload['security']=='open' and payload['passphrase']=='')
                    or (payload['security']=='wpa2' and 8<=len(payload['passphrase'])<=63
                        and payload['passphrase'].isascii())))
    elif op=='remote.disable':valid=not payload
    else:valid=False
    need(valid,400,'operation_not_allowed')
    return copy.deepcopy(payload)


class OwnerContract:
    def __init__(self,*,clock,pam,writer,origin):
        self.clock,self.pam,self.writer,self.origin=clock,pam,writer,origin
        self.sessions,self.intents={},{}
        self.revision=0;self.settings={'units':'F','idleSleepSec':60}

    def check_origin(self,origin):need(origin==self.origin,403,'origin_required')

    def check_password(self,user,password):
        need(user=='mirror' and bounded(password,128) and bool(password),401,'login_failed')
        try:
            authenticated=self.pam.authenticate('mirror',password)
            epoch=self.pam.account_epoch()
        except Exception:raise Refused(503,'authentication_unavailable') from None
        need(authenticated,401,'login_failed')
        need(epoch is not None,401,'login_failed')
        return epoch

    def login(self,user,password,*,origin):
        self.check_origin(origin)
        epoch=self.check_password(user,password)
        self.sessions={k:r for k,r in self.sessions.items() if self.clock()-r['seen']<900
                       and self.clock()-r['created']<28800 and r['epoch']==epoch}
        self.intents={k:r for k,r in self.intents.items() if r['session'] in self.sessions and r['expires']>self.clock()}
        need(len(self.sessions)<16,429,'session_limit')
        token,csrf=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
        self.sessions[digest(token)]={'csrf':digest(csrf),'created':self.clock(),
                                      'seen':self.clock(),'epoch':epoch}
        return {'session':token,'csrf':csrf}

    def cookie(self,token):
        need(secret(token),400,'invalid_session')
        return f'__Host-lumenos={token}; Secure; HttpOnly; SameSite=Strict; Path=/'

    def require(self,session):
        need(secret(session),401,'owner_session_required')
        key=digest(session);row=self.sessions.get(key)
        valid=(row is not None and self.clock()-row['seen']<900
               and self.clock()-row['created']<28800 and row['epoch']==self.pam.account_epoch()
               and row['epoch'] is not None)
        if not valid:
            self.sessions.pop(key,None)
            raise Refused(401,'owner_session_expired')
        row['seen']=self.clock()
        return key,row

    def mutation(self,session,csrf,origin):
        self.check_origin(origin)
        key,row=self.require(session)
        need(secret(csrf) and secrets.compare_digest(digest(csrf),row['csrf']),403,'csrf_required')
        return key,row

    def read_settings(self,session):
        self.require(session)
        return {'revision':self.revision,'settings':copy.deepcopy(self.settings)}

    def save_settings(self,value,*,revision,session,csrf,origin):
        self.mutation(session,csrf,origin)
        need(type(revision) is int and revision==self.revision,409,'settings_revision_changed')
        need(isinstance(value,dict) and set(value)=={'units','idleSleepSec'}
             and value['units'] in ('F','C') and type(value['idleSleepSec']) is int
             and 10<=value['idleSleepSec']<=3600,400,'settings_invalid')
        frozen=copy.deepcopy(value)
        try:self.writer('settings.replace',copy.deepcopy(frozen))
        except Exception:raise Refused(503,'settings_save_unconfirmed') from None
        self.settings=frozen;self.revision+=1
        return {'revision':self.revision}

    def reauthenticate(self,op,payload,password,*,session,csrf,origin):
        key,row=self.mutation(session,csrf,origin)
        payload=intent_payload(op,payload)
        epoch=self.check_password('mirror',password)
        need(epoch==row['epoch'],401,'owner_session_expired')
        self.intents={k:v for k,v in self.intents.items() if v['expires']>self.clock()}
        need(len(self.intents)<64,429,'intent_limit')
        token=secrets.token_urlsafe(32)
        self.intents[digest(token)]={'session':key,'op':op,'payload':digest(canonical(payload)),
                                     'revision':self.revision,'expires':self.clock()+60}
        return token

    def execute(self,op,payload,intent,*,session,csrf,origin):
        key,_=self.mutation(session,csrf,origin)
        payload=intent_payload(op,payload)
        need(secret(intent),403,'intent_required')
        row=self.intents.get(digest(intent))
        need(row is not None and row['session']==key and row['op']==op
             and row['payload']==digest(canonical(payload)) and row['revision']==self.revision
             and row['expires']>self.clock(),403,'intent_expired_or_changed')
        self.intents.pop(digest(intent)) # One use, including failed writer attempts.
        try:self.writer(op,payload)
        except Exception:raise Refused(503,'operation_not_completed') from None
        return {'status':'submitted'}

    def logout(self,*,session,csrf,origin):
        key,_=self.mutation(session,csrf,origin)
        self.sessions.pop(key,None)
        self.intents={k:v for k,v in self.intents.items() if v['session']!=key}
