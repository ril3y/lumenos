"""Executable API proposal, not a network daemon or a production credential store.

All state is volatile. Tests inject peer credentials/clock; an eventual transport
must obtain credentials from the kernel, never JSON. Nothing opens a socket,
device, file, URL, microphone or camera here. Do not install this as a service.
"""
from collections import deque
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
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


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


class Contract:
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
