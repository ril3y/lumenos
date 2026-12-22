"""Transport-neutral control policy, with no HTTP/TLS/PAM or socket dependency.

DisplayCore is the live persisted policy used by every adapter. LegacyContract
(and the Contract compatibility alias) is an offline historical proposal only;
its synthetic peer-UID API is never the live server's authorization mechanism.
"""
from collections import deque, OrderedDict
import copy
import hashlib
import json
import math
import re
import secrets
import time
import uuid

SCOPES = frozenset({'cards:write', 'notify:write', 'state:read', 'presence:read',
                    'requests:read', 'requests:answer'})


class Refused(Exception):
    def __init__(self, status, code, at=None):
        super().__init__(code)
        self.status, self.code, self.at = status, code, at  # at: optional field pointer, e.g. containers[2].w


def need(ok, status, code):
    if not ok: raise Refused(status, code)


def identifier(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value))


def text(value, bound, multiline=False):
    if not isinstance(value, str): return False
    try: size = len(value.encode('utf-8'))
    except UnicodeError: return False
    return (size <= bound
            and not any((ord(c) < 32 and not (multiline and c in '\n\t'))
                        or 127 <= ord(c) < 160 for c in value))


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def parse(raw):
    need(isinstance(raw, bytes) and 0 < len(raw) <= 16384, 400, 'invalid_json_size')
    def pairs(rows):
        out = {}
        for key, value in rows:
            need(key not in out, 400, 'duplicate_json_key')
            out[key] = value
        return out
    def constant(_): raise Refused(400, 'nonfinite_json')
    try: value = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, UnicodeError, RecursionError): raise Refused(400, 'invalid_json') from None
    def depth(v, n=0):
        need(n <= 12, 400, 'json_too_deep')
        if isinstance(v, float): need(math.isfinite(v), 400, 'nonfinite_json')
        if isinstance(v, dict):
            for child in v.values(): depth(child, n + 1)
        elif isinstance(v, list):
            for child in v: depth(child, n + 1)
    depth(value)
    need(isinstance(value, dict), 400, 'object_required')
    return value


def validate_card(value):
    need(isinstance(value, dict) and set(value) == {'title', 'body', 'items', 'ttl_seconds', 'priority'}, 400, 'card_fields')
    need(text(value['title'], 120) and value['title'].strip() != '', 400, 'card_title')
    need(text(value['body'], 4096, True), 400, 'card_body')
    need(isinstance(value['items'], list) and len(value['items']) <= 10
         and all(text(v, 240) for v in value['items']), 400, 'card_items')
    need(type(value['ttl_seconds']) is int and 5 <= value['ttl_seconds'] <= 300, 400, 'card_ttl')
    need(value['priority'] in ('normal', 'attention'), 400, 'card_priority')
    return copy.deepcopy(value)


class LegacyContract:
    def __init__(self, *, clock=time.monotonic, owner_uid, voice_uid):
        need(owner_uid != voice_uid, 400, 'owner_and_voice_must_be_distinct')
        self.clock, self.owner_uid, self.voice_uid = clock, owner_uid, voice_uid
        self.tokens, self.cards, self.requests, self.keys = {}, {}, {}, {}
        self.audit = deque(maxlen=512)
        self.buckets = {}
        self.target = None
        self.observed = {'awake': True, 'page': 'home', 'presence': False}

    def log(self, event, client=None):
        # No raw token, text, title/body/items, voice timestamp, or URL in audit.
        self.audit.append({'event': event, 'client_id': client, 'monotonic': self.clock()})

    def owner(self, peer_uid):
        need(peer_uid == self.owner_uid, 403, 'local_owner_required')

    def owner_pair(self, client_id, scopes, *, peer_uid):
        """Model of an already approved local action, never a LAN endpoint."""
        self.owner(peer_uid)
        need(identifier(client_id) and isinstance(scopes, (set, frozenset, list, tuple))
             and bool(scopes) and all(isinstance(v, str) for v in scopes)
             and set(scopes) <= SCOPES, 400, 'invalid_pairing')
        need(len(self.tokens) < 64, 409, 'token_limit')
        token = secrets.token_urlsafe(32)
        self.tokens[digest(token)] = {'client': client_id, 'scopes': frozenset(scopes)}
        self.log('client.pair', client_id)
        return token

    def owner_target(self, client_id, *, peer_uid):
        self.owner(peer_uid)
        need(any(r['client'] == client_id and {'requests:read', 'requests:answer', 'cards:write'} <= r['scopes']
                 for r in self.tokens.values()), 400, 'target_cannot_answer')
        self.target = client_id
        self.log('voice.target', client_id)

    def owner_revoke(self, client_id, *, peer_uid):
        self.owner(peer_uid)
        self.tokens = {h: r for h, r in self.tokens.items() if r['client'] != client_id}
        self.cards = {i: r for i, r in self.cards.items() if r['client'] != client_id}
        self.requests = {i: r for i, r in self.requests.items() if r['client'] != client_id}
        self.keys = {i: r for i, r in self.keys.items() if i[0] != client_id}
        self.buckets.pop(client_id, None)
        if self.target == client_id: self.target = None
        self.log('client.revoke', client_id)

    def expire(self):
        now = self.clock()
        self.cards = {i: r for i, r in self.cards.items() if r['expires'] > now}
        self.requests = {i: r for i, r in self.requests.items() if r['expires'] > now}
        self.keys = {i: r for i, r in self.keys.items() if r['expires'] > now}

    def auth(self, token, scopes):
        need(isinstance(token, str) and bool(re.fullmatch(r'[A-Za-z0-9_-]{43}', token)), 401, 'invalid_token')
        record = self.tokens.get(digest(token))
        need(record is not None, 401, 'invalid_token')
        client = record['client']
        if not set(scopes) <= record['scopes']:
            self.log('scope.refused', client)
            raise Refused(403, 'scope_required')
        now = self.clock()
        available, previous = self.buckets.get(client, (10., now))
        available = min(10., available + max(0., now - previous) * .5)
        if available < 1:
            self.log('rate.refused', client)
            raise Refused(429, 'rate_limited')
        self.buckets[client] = (available - 1., now)
        self.expire()
        return record

    def state(self, token):
        record = self.auth(token, {'state:read'})
        awake, page = self.observed.get('awake'), self.observed.get('page')
        result = {'schema': 1, 'display': {'awake': awake if type(awake) is bool else False,
                  'page': page if page in ('home', 'weather', 'tides', 'brief', 'assistant') else 'unknown'}}
        if 'presence:read' in record['scopes'] and type(self.observed.get('presence')) is bool:
            result['presence'] = self.observed['presence']
        self.log('state.read', record['client'])
        return result

    def cached(self, client, key, payload):
        need(identifier(key), 400, 'idempotency_key_required')
        fingerprint = digest(canonical(payload))
        found = self.keys.get((client, key))
        if found:
            need(found['fingerprint'] == fingerprint, 409, 'idempotency_conflict')
            return copy.deepcopy(found['response'])
        need(len(self.keys) < 512, 429, 'idempotency_limit')
        return None

    def remember(self, client, key, payload, response):
        self.keys[client, key] = {'fingerprint': digest(canonical(payload)),
                                  'response': copy.deepcopy(response), 'expires': self.clock() + 600}
        return response

    def create_card(self, client, payload, kind='card'):
        need(len(self.cards) < 16 and sum(r['client'] == client for r in self.cards.values()) < 8,
             409, 'card_limit')
        card_id = str(uuid.uuid4())
        self.cards[card_id] = {'client': client, 'payload': payload, 'kind': kind, 'expires': self.clock() + payload['ttl_seconds']}
        self.log('card.create', client)
        return {'schema': 1, 'id': card_id, 'ttl_seconds': payload['ttl_seconds']}

    def put_card(self, token, payload, *, key):
        client = self.auth(token, {'cards:write'})['client']
        payload = validate_card(payload)
        action = {'op': 'card', 'payload': payload}
        previous = self.cached(client, key, action)
        if previous is not None: return previous
        return self.remember(client, key, action, self.create_card(client, payload))

    def notify(self, token, payload, *, key):
        client = self.auth(token, {'notify:write'})['client']
        need(isinstance(payload, dict) and set(payload) == {'text'}
             and text(payload['text'], 500) and payload['text'].strip() != '', 400, 'notify_fields')
        action = {'op': 'notify', 'payload': payload}
        previous = self.cached(client, key, action)
        if previous is not None: return previous
        value = dict(title='Notification', body=payload['text'], items=[], ttl_seconds=10, priority='normal')
        response = self.create_card(client, value, kind='notify')
        self.log('notify.create', client)
        return self.remember(client, key, action, response)

    def delete_card(self, token, card_id):
        client = self.auth(token, {'cards:write'})['client']
        row = self.cards.get(card_id)
        need(row is None or row['client'] == client, 404, 'card_not_found')
        self.cards.pop(card_id, None)
        self.log('card.delete', client)

    def voice(self, payload, *, peer_uid):
        need(peer_uid == self.voice_uid, 403, 'voice_peer_required')
        need(isinstance(payload, dict) and set(payload) == {'schema', 'request_id', 'text', 'ts'}
             and type(payload['schema']) is int and payload['schema'] == 1
             and identifier(payload['request_id']) and text(payload['text'], 4096, True)
             and payload['text'].strip() != ''
             and (payload['ts'] is None or text(payload['ts'], 64)), 400, 'voice_event_invalid')
        self.expire()
        fingerprint = digest(canonical(payload))
        for request_id, row in self.requests.items():
            if row['source_id'] == payload['request_id']:
                need(fingerprint == row['fingerprint'], 409, 'voice_replay_conflict')
                return {'schema': 1, 'request_id': request_id, 'status': row['status']}
        need(self.target is not None, 503, 'no_selected_agent')
        need(len(self.requests) < 32, 429, 'voice_queue_full')
        request_id = str(uuid.uuid4())
        self.requests[request_id] = dict(client=self.target, source_id=payload['request_id'], fingerprint=fingerprint,
                                        text=payload['text'], expires=self.clock() + 300, status='pending',
                                        lease=None, lease_until=0., lease_token=None)
        self.log('voice.enqueue', self.target)
        return {'schema': 1, 'request_id': request_id, 'status': 'pending'}

    def poll(self, token):
        client = self.auth(token, {'requests:read'})['client']
        for request_id, row in self.requests.items():
            if row['client'] != client or row['status'] != 'pending' or row['lease_until'] > self.clock(): continue
            row.update(lease=secrets.token_urlsafe(24), lease_until=self.clock() + 30, lease_token=digest(token))
            self.log('request.lease', client)
            return {'schema': 1, 'request_id': request_id, 'text': row['text'], 'lease_id': row['lease'],
                    'lease_seconds': 30, 'expires_in': math.ceil(row['expires'] - self.clock())}
        return None

    def answer(self, token, request_id, lease_id, payload, *, key):
        client = self.auth(token, {'requests:answer', 'cards:write'})['client']
        need(identifier(request_id) and identifier(lease_id), 400, 'invalid_lease_fields')
        payload = validate_card(payload)
        action = dict(op='answer', request_id=request_id, lease_id=lease_id, payload=payload)
        previous = self.cached(client, key, action)
        if previous is not None: return previous
        row = self.requests.get(request_id)
        need(row is not None and row['client'] == client, 404, 'request_not_found')
        need(row['status'] == 'pending' and row['lease_until'] > self.clock()
             and row['lease_token'] == digest(token) and secrets.compare_digest(row['lease'] or '', lease_id),
             409, 'lease_expired_or_changed')
        response = self.create_card(client, payload)
        row.update(status='answered', text='', lease=None, lease_until=0., lease_token=None)
        self.log('request.answer', client)
        return self.remember(client, key, action, response)

    def renew(self, token, request_id, lease_id):
        client = self.auth(token, {'requests:read'})['client']
        need(identifier(request_id) and identifier(lease_id), 400, 'invalid_lease_fields')
        row = self.requests.get(request_id)
        need(row is not None and row['client'] == client, 404, 'request_not_found')
        need(row['status'] == 'pending' and row['lease_until'] > self.clock()
             and row['lease_token'] == digest(token) and secrets.compare_digest(row['lease'] or '', lease_id),
             409, 'lease_expired_or_changed')
        row['lease_until'] = min(row['expires'], self.clock() + 30)
        self.log('request.renew', client)
        return {'schema': 1, 'request_id': request_id, 'lease_seconds': math.ceil(row['lease_until'] - self.clock())}

    def face(self):
        """Read-only local display feed. Authenticated transport still required."""
        self.expire()
        return {'schema': 1, 'cards': [dict(id=i, client_id=r['client'], kind=r['kind'], **copy.deepcopy(r['payload']),
                                          expires_in=math.ceil(r['expires'] - self.clock()))
                                      for i, r in self.cards.items()]}


Contract=LegacyContract # Offline-prototype compatibility; the server uses only DisplayCore.

# Live v1 policy. Filesystem persistence belongs here; protocol/PAM/TLS code does not.
import importlib.util
import os
from pathlib import Path
import sqlite3
import stat

DISPLAY_SCOPES=frozenset({'cards:write','state:read'})
hashed=digest

def _schema_module(name='schema.py',module_name='lumenos_display_schema'):
    here=Path(__file__).resolve().parent
    path=here/name
    if not path.is_file():path=here/'server'/name # source-tree layout; installed files are flat
    spec=importlib.util.spec_from_file_location(module_name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

_DISPLAY_SCHEMA=_schema_module()
FACE=_schema_module('face.py','lumenos_face')
def validate_face(value):
    try:return FACE.validate(value)
    except FACE.Refused as exc:raise Refused(exc.status,exc.code,exc.at) from None
def normalize_face(value):
    """Validate a schema-1 or schema-2 face and return its schema-2 form."""
    try:return FACE.normalize(value)
    except FACE.Refused as exc:raise Refused(exc.status,exc.code,exc.at) from None

# Face bodies get their own bound: a 48 KiB schema-2 document (canonical bytes, FACE.MAX_BYTES2) plus the
# request wrapper. The generic agent/auth parse() limit above stays 16 KiB.
FACE_BODY_LIMIT=49152+4096
def face_body(raw):
    need(isinstance(raw,bytes) and len(raw)<=FACE_BODY_LIMIT,413,'face_too_large')
    return display_parse(raw)

ZONE_NAME=re.compile(r'[A-Za-z0-9_+-]{1,32}(/[A-Za-z0-9_+-]{1,32}){0,3}')
def zone_ok(name):
    if not isinstance(name,str) or ZONE_NAME.fullmatch(name) is None:return False
    import zoneinfo
    try:zoneinfo.ZoneInfo(name);return True
    except (ValueError,OSError,zoneinfo.ZoneInfoNotFoundError):return False
def system_zone(localtime=Path('/etc/localtime'),timezone=Path('/etc/timezone')):
    """The Mirror's configured IANA zone (set by lemonshatter): /etc/localtime's zoneinfo link, else
    /etc/timezone, else UTC. Read on every evaluation so a zone change applies at once."""
    try:
        target=os.readlink(localtime);name=target.split('zoneinfo/',1)[1]if 'zoneinfo/'in target else None
    except OSError:name=None
    if zone_ok(name):return name
    try:name=Path(timezone).read_text(encoding='ascii').strip()[:128]
    except (OSError,UnicodeError):name=None
    return name if zone_ok(name)else 'UTC'
def validate_display(value):
    try:return _DISPLAY_SCHEMA.display(value)
    except _DISPLAY_SCHEMA.Refused as exc:raise Refused(exc.status,exc.code) from None

def display_parse(raw):
    try:return _DISPLAY_SCHEMA.parse(raw)
    except _DISPLAY_SCHEMA.Refused as exc:raise Refused(exc.status,exc.code) from None

def private_dir(path):
    path=Path(path);info=path.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid() and stat.S_IMODE(info.st_mode)==0o700,503,'state_directory_not_private')
    return path

class GrantStore:
    def __init__(self,path):
        private_dir(path)
        target=path/'control.sqlite'
        fd=os.open(target,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,0o600)
        try:
            s=os.fstat(fd);need(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600,503,'store_not_private')
        finally:os.close(fd)
        self.db=sqlite3.connect(target)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS keys(id TEXT PRIMARY KEY, hash TEXT UNIQUE, name TEXT, scopes TEXT, created REAL, expires REAL, last_used REAL);
        CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER, value TEXT);
        INSERT OR IGNORE INTO settings VALUES(1,0,'{"units":"F","idleSleepSec":60}');
        CREATE TABLE IF NOT EXISTS metadata(id INTEGER PRIMARY KEY CHECK(id=1), utc REAL);
        CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, ts REAL, event TEXT, subject TEXT);
        CREATE TABLE IF NOT EXISTS face(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, value TEXT);
        INSERT OR IGNORE INTO face VALUES(1,0,NULL);
        CREATE TABLE IF NOT EXISTS face_history(revision INTEGER PRIMARY KEY, ts REAL NOT NULL, value TEXT);''')
        self.db.commit()
    def audit(self,utc,event,subject=''):
        self.db.execute('INSERT INTO audit(ts,event,subject) VALUES(?,?,?)',(utc,event,subject))
        self.db.execute('DELETE FROM audit WHERE seq <= (SELECT COALESCE(MAX(seq),0)-2048 FROM audit)')
    def create(self,name,scopes,expiry,utc):
        need(isinstance(name,str) and name.isprintable() and 0<len(name.encode())<=64,400,'key_name')
        need(isinstance(scopes,list) and bool(scopes) and all(isinstance(s,str)for s in scopes) and set(scopes)<=DISPLAY_SCOPES,400,'key_scopes')
        need(expiry is None or type(expiry) in (int,float) and math.isfinite(expiry) and utc<expiry<=utc+366*86400,400,'key_expiry')
        need(self.db.execute('SELECT COUNT(*) FROM keys').fetchone()[0]<64,409,'key_limit')
        token=secrets.token_urlsafe(32);keyid=secrets.token_hex(16)
        with self.db:
            self.db.execute('INSERT INTO keys VALUES(?,?,?,?,?,?,NULL)',(keyid,hashed(token),name,canonical(sorted(set(scopes))),utc,expiry))
            self.audit(utc,'key.created',keyid)
        return {'id':keyid,'key':token,'name':name,'scopes':sorted(set(scopes)),'expires_at':expiry}
    def lookup(self,token,utc):
        if not isinstance(token,str)or len(token)!=43:return None
        row=self.db.execute('SELECT id,name,scopes,expires FROM keys WHERE hash=?',(hashed(token),)).fetchone()
        if not row or row[3]is not None and row[3]<=utc:return None
        return {'id':row[0],'name':row[1],'scopes':json.loads(row[2])}
    def listing(self):
        return [dict(id=r[0],name=r[1],scopes=json.loads(r[2]),created=r[3],expires_at=r[4],last_used=r[5])for r in self.db.execute('SELECT id,name,scopes,created,expires,last_used FROM keys ORDER BY created')]
    def close(self):self.db.close()

def policy_entry(method):
    """Refusals are audited here even when no HTTP middleware is involved."""
    def invoke(self,*args,**kwargs):
        try:return method(self,*args,**kwargs)
        except Refused as error:
            self.refusal(error.code)
            raise
    return invoke

class DisplayCore:
    def __init__(self,path,*,clock=time.monotonic,utc=time.time,zone=system_zone):
        self.tokens=GrantStore(path);self.clock=clock;self._utc=utc;self._zone=zone
        old=self.tokens.db.execute('SELECT utc FROM metadata WHERE id=1').fetchone()
        self.utc_high=old[0]if old else 0.;self.persisted_utc=self.utc_high
        self.messages={};self.idempotency={};self.buckets={};self.revisions={};self.refusal_times={};self.peer_buckets={}
        self.generation=secrets.token_hex(16);self.seq=0;self.face_seen=None;self.face_layout=None;self.bucket_sweep=0;self.kiosk_principal=object();self.owner_principal=object()
        # Preview tags start from a per-process random base so a restarted daemon never reissues a p-tag
        # a renderer may still cache (p%d stays within ^[rp][0-9]{1,12}$: base < 2**31, +1 per preview).
        self.face_preview=None;self.face_preview_seq=secrets.randbelow(2**31);self.face_preview_audit=None
        # API3 renderers get a schema-1 projection of the server-resolved page; its r-tag is an opaque sequence that moves
        # whenever (revision, page, asleep) does, from a per-process random base (the daemon generation is the restart boundary).
        self.face_projection_seq=secrets.randbelow(2**31);self.face_projection_key=None;self.face_cache=None
    def clock_ready(self):
        now=self._utc()
        return math.isfinite(now) and now>=1767225600 and now+5>=self.utc_high
    def utc(self):
        now=self._utc();need(math.isfinite(now) and now>=1767225600 and now+5>=self.utc_high,503,'clock_not_synchronized')
        self.utc_high=max(now,self.utc_high)
        if self.utc_high-self.persisted_utc>=1:
            with self.tokens.db:self.tokens.db.execute('INSERT OR REPLACE INTO metadata VALUES(1,?)',(self.utc_high,))
            self.persisted_utc=self.utc_high
        return self.utc_high
    def close(self):self.tokens.close()
    def rate(self,key,capacity=30,seconds=60):
        now=self.clock()
        if now-self.bucket_sweep>=60:
            self.buckets={k:v for k,v in self.buckets.items()if now-v[1]<600};self.bucket_sweep=now
        old,when=self.buckets.get(key,(capacity,now));value=min(capacity,old+max(0,now-when)*capacity/seconds)
        need(value>=1,429,'rate_limited');need(key in self.buckets or len(self.buckets)<1024,429,'rate_limit_capacity')
        self.buckets[key]=(value-1,now)
    def rate_peer(self,namespace,peer,capacity,seconds):
        need(namespace in ('requests','passwords','owner-passwords'),500,'rate_namespace_invalid')
        store=self.peer_buckets.setdefault(namespace,OrderedDict());now=self.clock()
        old,when=store.pop(peer,(capacity,now));value=min(capacity,old+max(0,now-when)*capacity/seconds)
        store[peer]=(max(0,value-1)if value>=1 else value,now)
        while len(store)>256:store.popitem(last=False)
        need(value>=1,429,'rate_limited')
    def refund_peer(self,namespace,peer,capacity,seconds):
        # Return only an existing reservation; eviction never creates fresh state.
        store=self.peer_buckets.get(namespace,{})
        if peer not in store:return
        old,when=store[peer];now=self.clock()
        store[peer]=(min(capacity,old+max(0,now-when)*capacity/seconds+1),now)
    def refusal(self,code):
        now=self.clock()
        if now-self.refusal_times.get(code,-1000)<1:return
        self.refusal_times[code]=now
        try:
            with self.tokens.db:self.tokens.audit(self.utc(),'refused.'+code)
        except Exception:pass
    def expire(self):
        now=self.clock()
        for k,v in list(self.messages.items()):
            if v['expires']<=now:del self.messages[k];self.seq+=1
        self.idempotency={k:v for k,v in self.idempotency.items()if v['expires']>now}
        self.buckets={k:v for k,v in self.buckets.items()if now-v[1]<600}
    @policy_entry
    def frame(self,principal):
        need(principal is self.kiosk_principal,403,'local_surface_required')
        self.expire();return {'schema':1,'generation':self.generation,'seq':self.seq,'entries':[
            {'publisher':r['publisher'],'revision':r['revision'],'remaining_ms':max(1,int((r['expires']-self.clock())*1000)),
             'message':r['message']}for r in self.messages.values()]}
    @policy_entry
    def dismiss(self,principal,publisher,id,revision):
        need(principal is self.kiosk_principal,403,'local_surface_required')
        k=(publisher,id);row=self.messages.get(k)
        if row and row['revision']==revision:
            with self.tokens.db:self.tokens.audit(self.utc(),'display.dismiss',publisher)
            del self.messages[k];self.seq+=1
    @policy_entry
    def action(self,client,key,operation,payload):
        self.require_grant(client,'cards:write')
        need(identifier(key),400,'idempotency_key_required');cache=(client,key);fingerprint=hashed(canonical([operation,payload]))
        old=self.idempotency.get(cache)
        if old:
            need(old['fingerprint']==fingerprint,409,'idempotency_conflict');return old['response']
        need(len(self.idempotency)<512,429,'idempotency_limit')
        before_messages=self.messages.copy();before_revisions=self.revisions.copy();before_seq=self.seq
        if operation in ('show','notify'):
            value=validate_display(payload)
            need(value['type']not in ('image','gallery','media','audio'),422,'capability_unavailable')
            if operation=='notify':need(value['type']=='notify',400,'notify_type_required')
            k=(client,value['id']);old=self.messages.get(k)
            need(not old or value['replace'],409,'replace_required')
            need(old or len(self.messages)<16 and sum(r['publisher']==client for r in self.messages.values())<8,409,'display_limit')
            need(k in self.revisions or len(self.revisions)<4096,429,'revision_limit_restart_required')
            rev=self.revisions.get(k,0)+1;self.revisions[k]=rev
            self.messages.pop(k,None)
            if value['placement']!='toast':
                self.messages={key:row for key,row in self.messages.items()if row['message']['placement']=='toast'}
            else:
                toasts=[key for key,row in self.messages.items()if row['message']['placement']=='toast']
                while len(toasts)>=3:self.messages.pop(toasts.pop(0))
            self.messages[k]={'publisher':client,'revision':rev,'expires':self.clock()+value['ttl_s'],'message':value}
            response={'schema':1,'id':value['id'],'revision':rev,'status':'accepted','ttl_s':value['ttl_s'],'placement':value['placement']}
        elif operation=='clear':
            need(payload=={},400,'clear_fields');self.messages={k:r for k,r in self.messages.items()if k[0]!=client}
            response={'schema':1,'status':'cleared'}
        else:raise Refused(404,'route_not_found')
        self.seq+=1
        try:
            now=self.utc()
            with self.tokens.db:
                for retired in before_messages.keys()-self.messages.keys():
                    if operation in ('show','notify'):self.tokens.audit(now,'display.retire',retired[0]+'/'+retired[1])
                self.tokens.audit(now,'display.'+operation,client)
        except Exception:
            self.messages=before_messages;self.revisions=before_revisions;self.seq=before_seq;raise
        self.idempotency[cache]={'fingerprint':fingerprint,'response':response,'expires':self.clock()+3600}
        return response

    @policy_entry
    def authenticate_key(self,token):
        """Credential mapping only. Every operation rechecks its persisted grant."""
        row=self.tokens.lookup(token,self.utc());need(row is not None,401,'key_invalid_or_expired')
        return row['id']
    def require_grant(self,grant,scope):
        self.expire();need(identifier(grant),401,'grant_required');now=self.utc()
        row=self.tokens.db.execute('SELECT scopes,expires FROM keys WHERE id=?',(grant,)).fetchone()
        need(row is not None and (row[1]is None or row[1]>now),401,'grant_invalid_or_expired')
        self.rate('grant:'+grant);need(scope in json.loads(row[0]),403,'scope_required')
        with self.tokens.db:self.tokens.db.execute('UPDATE keys SET last_used=? WHERE id=?',(now,grant))
        return grant
    @policy_entry
    def revoke(self,principal,grant):
        need(principal is self.owner_principal,403,'owner_required')
        need(identifier(grant),400,'grant_invalid');now=self.utc()
        with self.tokens.db:
            self.tokens.db.execute('DELETE FROM keys WHERE id=?',(grant,));self.tokens.audit(now,'key.revoked',grant)
        self.messages={k:r for k,r in self.messages.items()if k[0]!=grant};self.seq+=1
    @policy_entry
    def delete(self,grant,id):
        self.require_grant(grant,'cards:write');need(identifier(id),400,'id_invalid')
        with self.tokens.db:self.tokens.audit(self.utc(),'display.delete',grant)
        self.messages.pop((grant,id),None);self.seq+=1
        return {'status':'cleared'}
    @policy_entry
    def touch_surface(self,principal,layout=None):
        need(principal is self.kiosk_principal,403,'local_surface_required');self.face_seen=self.clock();self.face_layout=layout if layout=='regions-v2'else None
    @policy_entry
    def state(self,grant):
        self.require_grant(grant,'state:read')
        with self.tokens.db:self.tokens.audit(self.utc(),'state.read',grant)
        return {'schema':1,'capabilities':{'display':True,'text_formats':['plain','markdown'],'placements':['toast','card','stage'],'placement_aliases':{'half':'card'},**({'layout':'regions-v2'}if self.face_layout=='regions-v2'and self.face_seen is not None and self.clock()-self.face_seen<5 else {}),'assets':False,'media':False,'audio':False},'status':'connected'if self.face_seen is not None and self.clock()-self.face_seen<5 else 'kiosk_unavailable'}
    @policy_entry
    def owner_view(self,principal):
        """Owner-only summary of the face: whether the renderer is live and what agents are showing."""
        need(principal is self.owner_principal,403,'owner_required');self.expire()
        names={row[0]:row[1] for row in self.tokens.db.execute('SELECT id,name FROM keys')}
        live=self.face_seen is not None and self.clock()-self.face_seen<5
        return {'connected':live,'layout':self.face_layout if live else None,
                'showing':[{'publisher':names.get(r['publisher'],'Removed key'),'type':r['message']['type'],'title':r['message'].get('title')or'',
                            'placement':r['message']['placement'],'remaining_s':max(0,int(r['expires']-self.clock()))}for r in self.messages.values()]}
    @policy_entry
    def read_settings(self,principal):
        need(principal is self.owner_principal or principal is self.kiosk_principal,403,'local_owner_required')
        revision,value=self.tokens.db.execute('SELECT revision,value FROM settings WHERE id=1').fetchone()
        return revision,json.loads(value)
    @policy_entry
    def save_settings(self,principal,value,revision):
        need(principal is self.owner_principal,403,'owner_required')
        need(type(revision)is int,400,'settings_revision_invalid');need(-2**63<=revision<2**63,409,'settings_revision_changed') # sqlite INTEGER range
        need(isinstance(value,dict)and {'units','idleSleepSec'}<=set(value) and set(value)<={'units','idleSleepSec','textScale'}and value['units']in ('F','C')and type(value['idleSleepSec'])is int and 10<=value['idleSleepSec']<=3600,400,'settings_invalid')
        settings=copy.deepcopy(value);scale=settings.get('textScale',1)
        need(type(scale)in (int,float) and scale in (.85,1,1.25,1.5),400,'text_scale_invalid');settings['textScale']=scale
        now=self.utc()
        with self.tokens.db:
            row=self.tokens.db.execute('UPDATE settings SET revision=revision+1,value=? WHERE id=1 AND revision=?',(canonical(settings),revision))
            need(row.rowcount==1,409,'settings_revision_changed');self.tokens.audit(now,'settings.saved')
        return {'revision':revision+1}

    # Owner face layout: its own revision (never 409s against settings), newest 10 kept in history.
    # NULL value = built-in DEFAULT. Audit subjects are revision numbers, never document contents.
    @policy_entry
    def read_face(self,principal):
        need(principal is self.owner_principal or principal is self.kiosk_principal,403,'local_owner_required')
        revision,value=self.tokens.db.execute('SELECT revision,value FROM face WHERE id=1').fetchone()
        return revision,None if value is None else json.loads(value)
    @policy_entry
    def face_history(self,principal):
        need(principal is self.owner_principal,403,'owner_required')
        return [{'revision':r,'ts':t}for r,t in self.tokens.db.execute('SELECT revision,ts FROM face_history ORDER BY revision DESC')]
    def _write_face(self,revision,value,event):
        need(type(revision)is int,400,'face_fields');need(-2**63<=revision<2**63,409,'face_revision_changed');now=self.utc()
        with self.tokens.db:
            row=self.tokens.db.execute('UPDATE face SET revision=revision+1,value=? WHERE id=1 AND revision=?',(value,revision))
            need(row.rowcount==1,409,'face_revision_changed')
            self.tokens.db.execute('INSERT OR REPLACE INTO face_history VALUES(?,?,?)',(revision+1,now,value))
            self.tokens.db.execute('DELETE FROM face_history WHERE revision NOT IN (SELECT revision FROM face_history ORDER BY revision DESC LIMIT 10)')
            self.tokens.audit(now,event,str(revision+1))
        self.face_preview=None # a stored write shows at once, not after the preview expires
        return {'revision':revision+1}
    @policy_entry
    def save_face(self,principal,value,revision):
        """Every save stores schema 2. A schema-1 save that would replace pages, a renamed Home or rules is refused
        (an old editor must not silently delete them); history revert is the explicit way back."""
        need(principal is self.owner_principal,403,'owner_required');face=normalize_face(value)
        if FACE.schema1(value):
            stored=self.read_face(principal)[1]
            if stored is not None and FACE.rich(FACE.resolve(stored)):raise Refused(409,'face_upgrade_required')
        return self._write_face(revision,canonical(face),'face.saved')
    @policy_entry
    def reset_face(self,principal,revision):
        need(principal is self.owner_principal,403,'owner_required')
        return self._write_face(revision,None,'face.reset')
    @policy_entry
    def revert_face(self,principal,revision,to):
        need(principal is self.owner_principal,403,'owner_required');need(type(to)is int,400,'face_fields');need(-2**63<=to<2**63,400,'face_history_unknown')
        row=self.tokens.db.execute('SELECT value FROM face_history WHERE revision=?',(to,)).fetchone()
        need(row is not None,400,'face_history_unknown')
        # Revalidate: a catalog change since that save must not resurrect a now-invalid face.
        # A schema-1 revision comes back as a new schema-2 revision.
        return self._write_face(revision,None if row[0]is None else canonical(normalize_face(json.loads(row[0]))),'face.reverted')
    @policy_entry
    def preview_face(self,principal,value,page=None):
        """One volatile 120 s slot for one page (default Home) with rules disabled; newest replaces it, restart clears it.
        The full document stays only here, never in history."""
        need(principal is self.owner_principal,403,'owner_required');value=normalize_face(value);now=self.clock()
        ids=[p['id']for p in value['pages']];page=ids[0]if page is None else page
        if not(isinstance(page,str)and page in ids):raise Refused(400,'face_page_invalid','page')
        if self.face_preview_audit is None or now-self.face_preview_audit>=10:
            with self.tokens.db:self.tokens.audit(self.utc(),'face.previewed',str(self.face_preview_seq+1))
            self.face_preview_audit=now
        self.face_preview_seq+=1;self.face_preview={'seq':self.face_preview_seq,'value':value,'page':page,'expires':now+120}
        return {'expiresInS':120}
    @policy_entry
    def clear_preview(self,principal):
        need(principal is self.owner_principal,403,'owner_required');self.face_preview=None
        return {}
    def preview_state(self):
        if self.face_preview and self.face_preview['expires']<=self.clock():self.face_preview=None
        return {'active':True,'expiresInS':max(1,math.ceil(self.face_preview['expires']-self.clock()))}if self.face_preview else {'active':False,'expiresInS':0}
    def stored_face(self):
        """(revision, schema-2 document) of the stored row, normalized in memory (never written back on a read)."""
        revision=self.tokens.db.execute('SELECT revision FROM face WHERE id=1').fetchone()[0]
        if self.face_cache is None or self.face_cache[0]!=revision:
            value=self.tokens.db.execute('SELECT value FROM face WHERE id=1').fetchone()[0]
            self.face_cache=(revision,FACE.resolve(None if value is None else json.loads(value)))
        return self.face_cache[0],copy.deepcopy(self.face_cache[1])
    def mirror_time(self):
        """The Mirror's wall clock for schedules: UTC epoch, IANA zone, and whether the clock is credible yet."""
        now=self._utc();valid=self.clock_ready();zone=self._zone()
        return {'epochS':math.floor(now)if isinstance(now,(int,float))and math.isfinite(now)else 0,'tz':zone if zone_ok(zone)else 'UTC','clockValid':valid}
    def scheduled(self,face):
        """The server's page selection: schedules only. The server has no trusted presence input, so motion never applies."""
        t=self.mirror_time();local=dict(FACE.local_time(t['epochS'],t['tz']),clockValid=t['clockValid'])
        return FACE.active_page(face,local,{'state':'unknown','monoS':self.clock(),'generation':self.generation},None)
    def now_showing(self,face):
        r=self.scheduled(face)
        return {'source':'schedule-prediction','page':r['page'],'asleep':r['asleep'],'why':r['why'],'nextBoundary':r['nextBoundary'],'motion':'not-applied'}
    def projection(self):
        """API3 delivery: (r-tag, schema-1 face of the resolved page; only its system slots while asleep)."""
        revision,face=self.stored_face();r=self.scheduled(face);key=(revision,r['page'],r['asleep'])
        if key!=self.face_projection_key:self.face_projection_seq+=1;self.face_projection_key=key
        return 'r%d'%self.face_projection_seq,FACE.project(face,r['page'],r['asleep'])
    def face_tag(self,schema=1):
        if self.preview_state()['active']:return 'p%d'%self.face_preview['seq']
        if schema==2:return 'r%d'%self.tokens.db.execute('SELECT revision FROM face WHERE id=1').fetchone()[0]
        return self.projection()[0]
    @policy_entry
    def face_document(self,principal,schema=1):
        """Kiosk delivery: (tag, document, expires_in_ms). schema 2 (API4): the stored document, tagged by revision;
        rules run in the renderer. schema 1 (API3, the default): the projection of the server-resolved page.
        The preview wins while active: a one-page projection with rules disabled, carrying its remaining monotonic
        lifetime in ms (>=1, <=120000) so the renderer can drop it on its own deadline even if the daemon is gone;
        stored faces (r-tags) never expire (None). NULL resolves to DEFAULT."""
        self.read_face(principal);now=self.clock();preview=self.face_preview
        if preview and preview['expires']>now:
            face=FACE.single_page(preview['value'],preview['page'])if schema==2 else FACE.project(preview['value'],preview['page'])
            return 'p%d'%preview['seq'],face,max(1,min(120000,math.floor((preview['expires']-now)*1000)))
        self.face_preview=None
        if schema==2:revision,face=self.stored_face();return 'r%d'%revision,face,None
        tag,face=self.projection();return tag,face,None
    @policy_entry
    def owner_face(self,principal):
        """GET /owner/face: the schema-2 face (schema-1 rows normalized in memory), DEFAULT, catalog, history, preview,
        warnings, the Mirror's clock and a schedule prediction of what it shows (not renderer evidence)."""
        need(principal is self.owner_principal,403,'owner_required');revision,face=self.stored_face();value=self.read_face(principal)[1]
        return {'revision':revision,'isDefault':value is None,'face':face,'default':FACE.resolve(None),'catalog':FACE.CATALOG,
                'history':self.face_history(principal),'preview':self.preview_state(),'warnings':FACE.warnings(face),
                'mirrorTime':self.mirror_time(),'nowShowing':self.now_showing(face)}

    @policy_entry
    def create_key(self,principal,name,scopes,expiry):
        need(principal is self.owner_principal,403,'owner_required')
        return self.tokens.create(name,scopes,expiry,self.utc())
    @policy_entry
    def list_keys(self,principal):
        need(principal is self.owner_principal,403,'owner_required')
        return self.tokens.listing()
