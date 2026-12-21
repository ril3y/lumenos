"""Offline proposal tests: no ports, device access, email, models or credentials."""
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('agent_contract', ROOT / 'services/lumenos-control/contract.py')
C = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(C)


class Clock:
    def __init__(self): self.now = 0.0
    def __call__(self): return self.now
    def advance(self, seconds): self.now += seconds


def card(**patch):
    return dict(title='Important emails', body='Two messages need your attention.',
                items=['From your agent, not an instruction to the Mirror'], ttl_seconds=60,
                priority='normal', **patch)


class AgentContract(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.api = C.Contract(clock=self.clock, owner_uid=501, voice_uid=502)
        self.token = self.pair('hermes', C.SCOPES)

    def pair(self, client, scopes):
        return self.api.owner_pair(client, scopes, peer_uid=501)

    def refused(self, status, call):
        with self.assertRaises(C.Refused) as cm: call()
        self.assertEqual(cm.exception.status, status)

    def voice(self, nonce='voice-1', **patch):
        return self.api.voice(dict(schema=1, request_id=nonce, text='Show important emails', ts=None, **patch), peer_uid=502)

    def test_pair_requires_trusted_owner_not_network_boolean(self):
        self.refused(403, lambda: self.api.owner_pair('other', {'cards:write'}, peer_uid=502))
        self.refused(400, lambda: self.pair('other', {'admin'}))
        self.refused(400, lambda: self.pair('other', [{}]))
        self.refused(401, lambda: self.api.state('default-token'))
        self.refused(401, lambda: self.api.state('\ud800'))

    def test_tokens_are_random_and_only_digests_are_retained(self):
        other = self.pair('other', {'state:read'})
        self.assertNotEqual(self.token, other)
        self.assertNotIn(self.token, repr(self.api.__dict__))
        self.assertIn(hashlib.sha256(self.token.encode()).hexdigest(), self.api.tokens)

    def test_revocation_is_immediate_even_for_idempotent_retry(self):
        self.api.put_card(self.token, card(), key='retry-1')
        self.api.owner_revoke('hermes', peer_uid=501)
        self.refused(401, lambda: self.api.put_card(self.token, card(), key='retry-1'))
        self.assertEqual(self.api.face()['cards'], [])

    def test_each_operation_checks_its_scope(self):
        state_only = self.pair('observer', {'state:read'})
        self.assertEqual(self.api.state(state_only)['display']['awake'], True)
        self.refused(403, lambda: self.api.put_card(state_only, card(), key='key'))
        self.refused(403, lambda: self.api.poll(state_only))
        cards_only = self.pair('sender', {'cards:write'})
        self.refused(403, lambda: self.api.state(cards_only))

    def test_state_never_exposes_sensors_and_presence_is_separately_scoped(self):
        token = self.pair('observer', {'state:read'})
        self.api.observed = {'awake': False, 'page': 'weather', 'presence': True,
                             'camera': 'secret-frame', 'audio': 'secret-samples', 'hostname': 'secret'}
        self.assertEqual(self.api.state(token), {'schema': 1, 'display': {'awake': False, 'page': 'weather'}})
        self.assertEqual(self.api.state(self.token)['presence'], True)

    def test_strict_json_bounds_duplicates_and_nonfinite_refused(self):
        for raw in [b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e999}', b'[]', b' ' * 16385,
                    b'{"x":' + b'['*15 + b'0' + b']'*15 + b'}']:
            self.refused(400, lambda raw=raw: C.parse(raw))
        self.assertEqual(C.parse(b'{"title":"hello"}'), {'title': 'hello'})

    def test_cards_are_plain_data_with_no_active_fields(self):
        for field in ('html', 'script', 'image_url', 'url', 'actions', 'owner_approved'):
            payload = card(); payload[field] = '<script>run()</script>'
            self.refused(400, lambda payload=payload: self.api.put_card(self.token, payload, key='invalid'))
        payload = card(); payload['body'] = '<img src=x onerror=alert(1)>'
        result = self.api.put_card(self.token, payload, key='literal')
        self.assertEqual(self.api.face()['cards'][0]['body'], payload['body'])
        self.assertIn('id', result)

    def test_card_text_and_scalar_bounds(self):
        for field, value in [('title', 'x'*121), ('body', 'x'*4097), ('items', ['x']*11),
                             ('ttl_seconds', True), ('ttl_seconds', 301), ('priority', 'system'),
                             ('body', '\ud800')]:
            payload = card(); payload[field] = value
            self.refused(400, lambda payload=payload: self.api.put_card(self.token, payload, key='bad'))

    def test_retry_is_idempotent_and_key_reuse_with_other_body_conflicts(self):
        first = self.api.put_card(self.token, card(), key='retry')
        self.assertEqual(first, self.api.put_card(self.token, card(), key='retry'))
        self.assertEqual(len(self.api.face()['cards']), 1)
        payload = card(); payload['body'] = 'Different'
        self.refused(409, lambda: self.api.put_card(self.token, payload, key='retry'))

    def test_clients_cannot_delete_each_others_cards(self):
        result = self.api.put_card(self.token, card(), key='own')
        other = self.pair('other', {'cards:write'})
        self.refused(404, lambda: self.api.delete_card(other, result['id']))
        self.api.delete_card(self.token, result['id'])
        self.api.delete_card(self.token, result['id'])

    def test_expiry_uses_monotonic_time_not_wall_clock(self):
        self.api.put_card(self.token, card(), key='expiry')
        self.clock.advance(61)
        self.assertEqual(self.api.face()['cards'], [])

    def test_card_quota_is_bounded(self):
        for n in range(8): self.api.put_card(self.token, card(), key=str(n))
        self.refused(409, lambda: self.api.put_card(self.token, card(), key='overflow'))

    def test_voice_is_unix_identity_bound_and_has_no_audio_fields(self):
        self.refused(403, lambda: self.api.voice({}, peer_uid=501))
        payload = dict(schema=1, request_id='voice-1', text='hello', ts=None, audio='raw')
        self.refused(400, lambda: self.api.voice(payload, peer_uid=502))
        self.refused(503, lambda: self.voice())

    def test_voice_duplicate_is_not_another_request_and_changed_replay_refuses(self):
        self.api.owner_target('hermes', peer_uid=501)
        first = self.voice()
        self.assertEqual(first, self.voice())
        payload = dict(schema=1, request_id='voice-1', text='different', ts=None)
        self.refused(409, lambda: self.api.voice(payload, peer_uid=502))
        self.assertNotEqual(first['request_id'], 'voice-1')

    def test_transcript_goes_only_to_the_selected_agent(self):
        self.api.owner_target('hermes', peer_uid=501); self.voice()
        other = self.pair('other', {'requests:read'})
        self.assertIsNone(self.api.poll(other))
        leased = self.api.poll(self.token)
        self.assertEqual(leased['text'], 'Show important emails')
        self.assertIsNone(self.api.poll(self.token), 'live lease prevents concurrent delivery')

    def test_expired_lease_redelivers_but_old_lease_cannot_answer(self):
        self.api.owner_target('hermes', peer_uid=501); self.voice()
        first = self.api.poll(self.token); self.clock.advance(31)
        fresh = self.api.poll(self.token)
        self.assertNotEqual(first['lease_id'], fresh['lease_id'])
        self.refused(409, lambda: self.api.answer(self.token, first['request_id'], first['lease_id'], card(), key='old'))
        answer = self.api.answer(self.token, fresh['request_id'], fresh['lease_id'], card(), key='answer')
        self.assertEqual(answer, self.api.answer(self.token, fresh['request_id'], fresh['lease_id'], card(), key='answer'))
        self.assertIsNone(self.api.poll(self.token))

    def test_another_agent_cannot_answer_a_stolen_request_id_or_lease(self):
        self.api.owner_target('hermes', peer_uid=501); self.voice()
        leased = self.api.poll(self.token)
        other = self.pair('other', C.SCOPES)
        self.refused(404, lambda: self.api.answer(other, leased['request_id'], leased['lease_id'], card(), key='steal'))

    def test_malformed_lease_fields_refuse_instead_of_raising_type_errors(self):
        self.refused(400, lambda: self.api.renew(self.token, {}, []))
        self.refused(400, lambda: self.api.answer(self.token, 'request-id', [], card(), key='bad'))

    def test_lease_renewal_allows_slow_agent_but_never_extends_request_lifetime(self):
        self.api.owner_target('hermes', peer_uid=501); self.voice()
        leased = self.api.poll(self.token)
        self.clock.advance(20)
        self.assertEqual(self.api.renew(self.token, leased['request_id'], leased['lease_id'])['lease_seconds'], 30)
        self.clock.advance(20)
        self.assertIsNone(self.api.poll(self.token))
        self.clock.advance(11)
        self.refused(409, lambda: self.api.renew(self.token, leased['request_id'], leased['lease_id']))
        newer = self.api.poll(self.token)
        self.clock.advance(250)
        self.refused(404, lambda: self.api.renew(self.token, newer['request_id'], newer['lease_id']))

    def test_lease_is_bound_to_the_actual_token_not_only_client_name(self):
        self.api.owner_target('hermes', peer_uid=501); self.voice()
        leased = self.api.poll(self.token)
        rotated = self.pair('hermes', C.SCOPES)
        self.refused(409, lambda: self.api.renew(rotated, leased['request_id'], leased['lease_id']))
        self.refused(409, lambda: self.api.answer(rotated, leased['request_id'], leased['lease_id'], card(), key='other-token'))

    def test_notify_scope_does_not_grant_card_or_state_access(self):
        token = self.pair('reminder', {'notify:write'})
        result = self.api.notify(token, {'text': 'A short reminder'}, key='notify')
        self.assertEqual(result, self.api.notify(token, {'text': 'A short reminder'}, key='notify'))
        self.assertEqual(self.api.face()['cards'][0]['kind'], 'notify')
        self.refused(403, lambda: self.api.put_card(token, card(), key='card'))
        self.refused(403, lambda: self.api.state(token))
        self.clock.advance(11)
        self.assertEqual(self.api.face()['cards'], [])

    def test_state_values_are_scalar_allowlisted_even_with_corrupt_local_feed(self):
        self.api.observed = {'awake': {'camera': 'secret'}, 'page': {'text':'private'}, 'presence': 'unknown'}
        self.assertEqual(self.api.state(self.token), {'schema':1,'display':{'awake':False,'page':'unknown'}})

    def test_voice_request_expires_and_queue_is_bounded(self):
        self.api.owner_target('hermes', peer_uid=501)
        for n in range(32): self.voice(str(n))
        self.refused(429, lambda: self.voice('overflow'))
        self.clock.advance(301)
        self.assertIsNone(self.api.poll(self.token))
        self.voice('after-expiry')

    def test_rate_limit_is_checked_before_mutation(self):
        for n in range(10): self.api.state(self.token)
        self.refused(429, lambda: self.api.put_card(self.token, card(), key='over-rate'))
        self.assertEqual(self.api.face()['cards'], [])
        self.clock.advance(2)
        self.api.put_card(self.token, card(), key='now-allowed')

    def test_audit_retains_metadata_not_transcripts_cards_or_tokens(self):
        self.api.owner_target('hermes', peer_uid=501); self.voice()
        self.api.put_card(self.token, card(), key='metadata')
        raw = json.dumps(list(self.api.audit))
        for secret in (self.token, 'Show important emails', 'Two messages need your attention.'):
            self.assertNotIn(secret, raw)
        self.assertIn('card.create', raw)
        self.assertIn('voice.enqueue', raw)


if __name__ == '__main__': unittest.main()
