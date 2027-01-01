"""Wake-word indicator adapter: strict lines, peer credentials, renderer-ACKed leases and voice
states, dead-man expiry, coalescing and rate limits. Real AF_UNIX sockets in a temp dir; the
wake-word client from services/lumenos-wakeword talks to it unmodified."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
spec = importlib.util.spec_from_file_location('indicator_under_test', BASE / 'indicator.py')
I = importlib.util.module_from_spec(spec)
spec.loader.exec_module(I)
sys.path.insert(0, str(ROOT / 'services/lumenos-wakeword'))
from lumenos_wakeword import indicator as client_mod  # noqa: E402


class Clock:
    def __init__(self):
        self.offset = 0.0

    def __call__(self):
        return time.monotonic() + self.offset


def line(**value):
    return (json.dumps({'schema': 1, **value}) + '\n').encode()


class Renderer:
    """Polls the feed like the kiosk renderer and ACKs, per surface, what it 'drew' (contract
    7.1). visible=False plays a hidden document: both surfaces 'hidden'."""

    def __init__(self, indicator, visible=True, every=0.02):
        self.indicator, self.visible, self.every, self.task = indicator, visible, every, None

    @staticmethod
    def surfaces(feed, visible=True):
        if not visible:
            return 'hidden', 'hidden'
        glyph = 'shown' if feed['indicator']['kind'] else 'cleared'
        modal = 'cleared' if feed['voice']['state'] in ('idle', 'answered') else 'shown'
        return glyph, modal

    def ack_once(self):
        feed = self.indicator.feed()
        self.indicator.acknowledge(feed['indicator']['seq'], feed['voice']['seq'], *self.surfaces(feed, self.visible))

    async def run(self):
        while True:
            self.ack_once()
            await asyncio.sleep(self.every)

    def __enter__(self):
        self.task = asyncio.ensure_future(self.run())
        return self

    def __exit__(self, *exc):
        self.task.cancel()


def ui_state(path, **fields):
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    mono = fields.get('mono_ms', int(time.monotonic() * 1000))
    frame = {'schema': 1, 'boot_id': boot, 'generation': 'a' * 32, 'seq': 1, 'mono_ms': mono,
             'valid_for_ms': 3000, 'active': False, 'asleep': False, 'page': 'home',
             'why': 'home', 'wake': 'none', 'mode': 'pass'}
    value = {'scene': 'day', 'awake': True, 'policyStatus': 'shared-policy', 'backlightMode': 'full',
             'ts': time.time(), 'policy_api': 2, 'boot_id': boot, 'mono_ms': mono,
             'faceSleep': {'status': 'fresh', 'mode': 'pass', 'why': 'home', 'frame': frame}}
    value.update(fields)
    path.write_text(json.dumps(value))
    os.chmod(path, 0o644)


class Parsing(unittest.TestCase):
    def test_strict_lines(self):
        ok = I.parse_line(line(op='release', lease_id='abc'))
        self.assertEqual(ok['op'], 'release')
        bad = [b'', b'{}', b'{"schema":1,"op":"release","lease_id":"a"}',                  # no newline
               b'{"schema":1,"op":"release","lease_id":"a"}\n\n',
               b'{"schema":1,"schema":1,"op":"release","lease_id":"a"}\n',               # duplicate key
               b'{"schema":true,"op":"release","lease_id":"a"}\n',
               b'{"schema":2,"op":"release","lease_id":"a"}\n',
               b'{"schema":1,"op":"release","lease_id":"a","extra":1}\n',
               b'{"schema":1,"op":"shell"}\n', b'[1]\n', b'\xff\n',
               b'{"schema":1,"op":"voice","state":"wake","request_id":"0123456789abcdef","ttl_s":NaN}\n',
               line(op='toast', slot='status', text='x' * 5000, level='info', ttl_s=5)]
        for raw in bad:
            with self.assertRaises(I.IndicatorError, msg=raw[:60]):
                I.parse_line(raw)

    def test_display_must_be_known_awake(self):
        """Missing, stale, untrusted, fail-awake-without-policy or off state is NOT awake (the
        probe's 'missing ui state' case classified it awake)."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            self.assertTrue(I.display_asleep(Path('/nonexistent/voice-review-state')), 'missing state is not awake')
            self.assertFalse(I.display_awake(path))
            ui_state(path)
            self.assertTrue(I.display_awake(path))
            self.assertFalse(I.display_awake(path, owners={os.getuid() + 1}), 'untrusted owner')
            for fields, why in (({'awake': False}, 'asleep'), ({'backlightMode': 'off'}, 'backlight off'),
                                ({'policyStatus': 'unavailable'}, 'fail-awake without the shared policy'),
                                ({'awake': 'yes'}, 'not a boolean'), ({'ts': time.time() - 60}, 'stale'),
                                ({'ts': time.time() + 30}, 'future (clock step)'), ({'ts': None}, 'no ts')):
                ui_state(path, **fields)
                self.assertFalse(I.display_awake(path), why)
            ui_state(path)
            os.chmod(path, 0o666)
            self.assertFalse(I.display_awake(path), 'world-writable')
            os.chmod(path, 0o644)
            link = Path(folder) / 'link.json'
            link.symlink_to(path)
            self.assertFalse(I.display_awake(link), 'symlink')

    def test_playback_exceptions_need_explicit_non_quiet_full_brightness(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            for fields, quiet in (({}, True), ({'quiet': False}, False), ({'quiet': True}, True),
                                  ({'quiet': False, 'backlightMode': 'quiet'}, True)):
                ui_state(path, **fields)
                state = I.DisplayState(path)
                self.assertTrue(state())
                self.assertIs(state.quiet, quiet)

    def test_display_state_needs_a_live_writer(self):
        """A frozen writer is not fresh even if a wall-clock step makes its ts look current."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            mono = [100.0]
            wall = [2000000000.0]
            ui_state(path, ts=wall[0], mono_ms=int(mono[0]*1000))
            state = I.DisplayState(path, utc=lambda: wall[0], clock=lambda: mono[0])
            self.assertTrue(state())
            mono[0] += 11
            wall[0] += 1                       # wall clock stepped back: ts still looks 1 s old
            self.assertFalse(state(), 'ts unchanged for 11 s of monotonic time')
            ui_state(path, ts=wall[0], mono_ms=int(mono[0]*1000))
            mono[0] += 1
            self.assertTrue(state(), 'the writer moved again')
            wall[0] += 3600                    # clock step forward
            mono[0] += 1
            self.assertFalse(state())


RID_A, RID_B = 'a' * 16, 'b' * 16


class Semantics(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = Clock()
        self.toasts = []
        self.awake = True
        self.ind = I.Indicator(clock=self.clock, utc=lambda: 2000000000.0, awake=lambda: self.awake,
                               toast=lambda *a: self.toasts.append(a))
        self.ind.ack_wait_s = 0.3
        self.ind.renew_wait_s = 0.3

    async def call(self, **value):
        return json.loads(await I.answer(self.ind, line(**value)))

    async def test_default_is_fail_closed(self):
        ind = I.Indicator()
        with Renderer(ind):
            reply = json.loads(await I.answer(ind, line(op='lease', kind='mic-listening', ttl_s=30)))
        self.assertEqual(reply, {'ok': False, 'error': 'indicator_not_visible'})

    async def test_lease_requires_fresh_shown_ack_of_current_seq(self):
        self.assertEqual(await self.call(op='lease', kind='mic-listening', ttl_s=30), {'ok': False, 'error': 'indicator_not_visible'})
        self.assertIsNone(self.ind.kind, 'a refused lease does not keep the glyph')
        # An ACK of an old sequence, a hidden page or a 'cleared' glyph never confirms.
        self.ind.acknowledge(self.ind.indicator_seq, self.ind.voice_seq, 'shown', 'cleared')
        self.assertEqual((await self.call(op='lease', kind='mic-listening', ttl_s=30))['error'], 'indicator_not_visible')
        with Renderer(self.ind, visible=False):
            self.assertEqual((await self.call(op='lease', kind='mic-listening', ttl_s=30))['error'], 'indicator_not_visible')
        with Renderer(self.ind):
            granted = await self.call(op='lease', kind='mic-listening', ttl_s=30)
            self.assertEqual(set(granted), {'ok', 'lease_id', 'ttl_s'})
            self.assertEqual(granted['ttl_s'], I.LEASE_GRANT_S, 'the grant is short, not the requested 30 s')
            self.assertEqual(self.ind.feed()['indicator']['kind'], 'mic-listening')
            renewed = await self.call(op='renew', lease_id=granted['lease_id'], ttl_s=30)
            self.assertEqual(renewed, {'ok': True, 'lease_id': granted['lease_id'], 'ttl_s': I.LEASE_GRANT_S})
        self.assertEqual((await self.call(op='renew', lease_id='never', ttl_s=30))['error'], 'lease_unknown')

    async def test_card_visible_needs_a_fresh_ack_of_that_exact_revision_and_generation_while_awake(self):
        gen, other = 'a' * 32, 'b' * 32
        card = {'publisher': 'app_boo', 'id': 'playing', 'revision': 4, 'generation': gen, 'state': 'shown'}
        self.ind.awake = lambda: True
        self.assertFalse(self.ind.card_visible('app_boo', 'playing', 4, gen))
        self.ind.acknowledge(0, 0, 'cleared', 'cleared', card)
        self.assertTrue(self.ind.card_visible('app_boo', 'playing', 4, gen))
        for args in (('app_boo', 'playing', 3, gen), ('app_boo', 'other', 4, gen), ('app_x', 'playing', 4, gen),
                     ('app_boo', 'playing', 4, other)):
            self.assertFalse(self.ind.card_visible(*args), args)
        # A new control process (new Indicator, new generation) never accepts an old receipt.
        fresh = I.Indicator()
        fresh.awake = lambda: True
        fresh.acknowledge(0, 0, 'cleared', 'cleared', card)
        self.assertFalse(fresh.card_visible('app_boo', 'playing', 4, other))
        self.ind.acknowledge(0, 0, 'cleared', 'cleared', dict(card, state='cleared'))
        self.assertFalse(self.ind.card_visible('app_boo', 'playing', 4, gen))
        self.ind.acknowledge(0, 0, 'cleared', 'cleared', card)
        self.ind.awake = lambda: False
        self.assertFalse(self.ind.card_visible('app_boo', 'playing', 4, gen))
        for bad in (dict(card, revision=0), dict(card, state='hidden'), dict(card, extra=1), dict(card, publisher='a/b'),
                    dict(card, generation='xyz'), {k: v for k, v in card.items() if k != 'generation'}):
            with self.assertRaises(Exception):
                self.ind.acknowledge(0, 0, 'cleared', 'cleared', bad)

    async def test_probe_ack_disappeared_lease_is_bounded(self):
        """Probe 'ack disappeared': a 120 s request no longer leaves 117 s of authorization
        after the renderer goes away. The grant is 4 s, the server revokes once the ACK is
        stale, renew refuses, and the glyph is held only through the capture-stop grace."""
        with Renderer(self.ind):
            granted = await self.call(op='lease', kind='mic-listening', ttl_s=120)
        self.assertEqual(granted['ttl_s'], I.LEASE_GRANT_S)
        row = self.ind.leases[granted['lease_id']]
        self.clock.offset += 3
        self.assertFalse(self.ind._fresh())
        self.ind.sweep()
        self.assertTrue(row['revoked'], 'a stale ACK revokes the lease')
        self.assertLessEqual(row['expires'] - self.clock(), 1.0 + 1e-6)
        self.assertEqual((await self.call(op='renew', lease_id=granted['lease_id'], ttl_s=120))['error'], 'indicator_not_visible')
        self.assertEqual(self.ind.feed()['indicator']['kind'], 'mic-listening', 'glyph held while capture may still be stopping')
        self.clock.offset += 1 + I.CAPTURE_STOP_GRACE_S
        self.assertIsNone(self.ind.feed()['indicator']['kind'], 'glyph gone after grant + stop grace')
        self.assertEqual((await self.call(op='renew', lease_id=granted['lease_id'], ttl_s=120))['error'], 'lease_expired')

    async def test_hidden_ack_revokes_at_once(self):
        with Renderer(self.ind):
            granted = await self.call(op='lease', kind='mic-listening', ttl_s=30)
        feed = self.ind.feed()
        self.ind.acknowledge(feed['indicator']['seq'], feed['voice']['seq'], 'hidden', 'hidden')
        self.assertTrue(self.ind.leases[granted['lease_id']]['revoked'])
        with Renderer(self.ind):
            self.assertEqual((await self.call(op='renew', lease_id=granted['lease_id'], ttl_s=30))['error'], 'indicator_not_visible',
                             'a revoked lease is not revived by a later good ACK')

    async def test_stalled_renew_expires(self):
        """Client stops renewing (stalled): server-side grant runs out, renew is lease_expired."""
        with Renderer(self.ind):
            granted = await self.call(op='lease', kind='mic-recording', ttl_s=5)
            self.clock.offset += I.LEASE_GRANT_S + 0.01
            self.assertEqual((await self.call(op='renew', lease_id=granted['lease_id'], ttl_s=5))['error'], 'lease_expired')
            self.assertEqual(self.ind.feed()['indicator']['kind'], 'mic-recording', 'still inside the stop grace')
            self.clock.offset += I.CAPTURE_STOP_GRACE_S
            self.assertIsNone(self.ind.feed()['indicator']['kind'])

    async def test_release_drops_glyph_at_once(self):
        with Renderer(self.ind):
            listening = await self.call(op='lease', kind='mic-listening', ttl_s=30)
            seq = self.ind.indicator_seq
            recording = await self.call(op='lease', kind='mic-recording', ttl_s=30)
            self.assertEqual(self.ind.feed()['indicator'], {'kind': 'mic-recording', 'seq': seq + 1})
            self.assertEqual(await self.call(op='release', lease_id=recording['lease_id']), {'ok': True})
            self.assertEqual(self.ind.feed()['indicator']['kind'], 'mic-listening')
            self.assertEqual(await self.call(op='release', lease_id=recording['lease_id']), {'ok': True}, 'idempotent')
            await self.call(op='release', lease_id=listening['lease_id'])
        self.assertEqual(self.ind.feed()['indicator']['kind'], None)

    async def test_probe_listening_while_asleep_refused_both_kinds(self):
        """Probe 'listening while asleep': both kinds refused, nothing published."""
        self.awake = False
        with Renderer(self.ind):
            seq = self.ind.indicator_seq
            for kind in ('mic-listening', 'mic-recording'):
                self.assertEqual(await self.call(op='lease', kind=kind, ttl_s=30), {'ok': False, 'error': 'indicator_not_visible'}, kind)
            self.assertEqual((self.ind.kind, self.ind.indicator_seq), (None, seq), 'nothing published while asleep')
            self.assertEqual(await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=10),
                             {'ok': False, 'error': 'indicator_not_visible'})
            self.assertEqual(self.ind.feed()['voice']['state'], 'idle')

    async def test_asleep_transition_after_grant_revokes_and_clears(self):
        with Renderer(self.ind):
            granted = await self.call(op='lease', kind='mic-listening', ttl_s=30)
            self.assertEqual(await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=30), {'ok': True, 'visible': True})
            self.awake = False
            self.ind.sweep()
            self.assertTrue(self.ind.leases[granted['lease_id']]['revoked'])
            self.assertEqual(self.ind.feed()['voice']['state'], 'idle', 'modal cleared, request retired')
            self.assertEqual((await self.call(op='renew', lease_id=granted['lease_id'], ttl_s=30))['error'], 'indicator_not_visible')
            # Probe 'same wake after screen sleeps': never visible:true again.
            self.assertEqual(await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=30), {'ok': False, 'error': 'stale_request'})
            self.awake = True
            self.assertEqual(await self.call(op='voice', state='listening', request_id=RID_A, ttl_s=30), {'ok': False, 'error': 'stale_request'})

    async def test_asleep_during_the_ack_wait(self):
        async def sleep_soon():
            await asyncio.sleep(0.05)
            self.awake = False
        task = asyncio.ensure_future(sleep_soon())
        # No renderer yet: the lease is pending when the display goes dark.
        self.assertEqual(await self.call(op='lease', kind='mic-listening', ttl_s=30), {'ok': False, 'error': 'indicator_not_visible'})
        await task
        self.assertIsNone(self.ind.kind)
        self.awake = True
        task = asyncio.ensure_future(sleep_soon())
        reply = await self.call(op='voice', state='wake', request_id=RID_B, ttl_s=30)
        await task
        self.assertEqual(reply, {'ok': True, 'visible': False})
        # A renderer that ACKs after the display went dark confirms nothing.
        with Renderer(self.ind):
            await asyncio.sleep(0.05)
            self.assertFalse(self.ind.voice_visible(self.ind.voice_seq))
            self.assertEqual(await self.call(op='lease', kind='mic-listening', ttl_s=30), {'ok': False, 'error': 'indicator_not_visible'})

    async def test_keepalive_uses_the_same_predicate(self):
        """Same-state updates never return an early visible:true: hidden page, stale ACK, or
        the renderer's error hold having closed the modal all make the keep-alive false."""
        with Renderer(self.ind):
            await self.call(op='lease', kind='mic-listening', ttl_s=30)
            self.assertEqual(await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=30), {'ok': True, 'visible': True})
            self.assertEqual(await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=30), {'ok': True, 'visible': True})
        self.clock.offset += I.ACK_FRESH_S + 0.1
        self.assertEqual(await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=30), {'ok': True, 'visible': False}, 'stale ACK')
        with Renderer(self.ind):
            self.assertEqual(await self.call(op='voice', state='error', request_id=RID_A, ttl_s=6, text="Didn't catch that"), {'ok': True, 'visible': True})
        feed = self.ind.feed()
        # The renderer's 4 s error hold closed the modal: it reports voice 'hidden' for this seq.
        self.ind.acknowledge(feed['indicator']['seq'], feed['voice']['seq'], 'cleared' if not feed['indicator']['kind'] else 'shown', 'hidden')
        self.assertEqual(await self.call(op='voice', state='error', request_id=RID_A, ttl_s=6, text="Didn't catch that"), {'ok': True, 'visible': False})

    async def test_voice_waits_for_ack_of_that_seq(self):
        self.assertEqual(await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=10), {'ok': True, 'visible': False})
        with Renderer(self.ind):
            self.assertEqual(await self.call(op='voice', state='listening', request_id=RID_A, ttl_s=10, level=0.4), {'ok': True, 'visible': True})
            self.assertEqual(self.ind.feed()['voice']['state'], 'listening')
            self.assertEqual(await self.call(op='voice', state='thinking', request_id=RID_A, ttl_s=60, text='turn on the lights'), {'ok': True, 'visible': True})
            feed = self.ind.feed()['voice']
            self.assertEqual((feed['state'], feed['text'], feed['request_id']), ('thinking', 'turn on the lights', RID_A))
            self.assertEqual(await self.call(op='voice', state='answered', request_id=RID_A, ttl_s=4), {'ok': True, 'visible': True},
                             'answered is confirmed by the cleared modal, not a visible one')
        status = self.ind.status()
        self.assertEqual((status['last_result'], status['last_wake_utc']), ('answered', 2000000000))
        self.assertNotIn('turn on', json.dumps(status), 'no transcript in owner status')
        self.clock.offset += 4.01
        self.assertEqual(self.ind.feed()['voice']['state'], 'idle', 'ttl dead-man clears the modal')

    async def test_cleared_states_are_not_shown_states(self):
        """An ACK claiming the modal is 'shown' does not confirm answered/idle, and 'cleared'
        does not confirm wake."""
        def acker(surface):
            feed = self.ind.feed()
            self.ind.acknowledge(feed['indicator']['seq'], feed['voice']['seq'], 'cleared', surface)
        self.ind.ack_wait_s = 0.05
        acker('cleared')
        reply = await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=10)
        self.assertEqual(reply['visible'], False)
        acker('cleared')
        self.assertEqual((await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=10))['visible'], False)
        acker('shown')
        self.assertEqual((await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=10))['visible'], True)
        await self.call(op='voice', state='answered', request_id=RID_A, ttl_s=4)
        acker('shown')
        self.assertEqual((await self.call(op='voice', state='answered', request_id=RID_A, ttl_s=4))['visible'], False)
        acker('cleared')
        self.assertEqual((await self.call(op='voice', state='answered', request_id=RID_A, ttl_s=4))['visible'], True)

    async def test_probe_late_answer_after_newer_wake(self):
        """Probe 'late answer after newer wake' plus every other delayed old state."""
        with Renderer(self.ind):
            await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=30)
            await self.call(op='voice', state='thinking', request_id=RID_A, ttl_s=30)
            self.assertEqual(await self.call(op='voice', state='wake', request_id=RID_B, ttl_s=30), {'ok': True, 'visible': True})
            seq = self.ind.voice_seq
            for state, extra in (('answered', {}), ('error', {'text': 'Hermes didn\'t answer'}), ('listening', {'level': 0.5}),
                                 ('thinking', {}), ('wake', {})):
                self.assertEqual(await self.call(op='voice', state=state, request_id=RID_A, ttl_s=30, **extra),
                                 {'ok': False, 'error': 'stale_request'}, state)
            self.assertEqual(await self.call(op='voice', state='idle', request_id=RID_A, ttl_s=2), {'ok': True, 'visible': False},
                             'an old idle is a no-op')
            current = self.ind.feed()['voice']
            self.assertEqual((current['state'], current['request_id'], current['seq']), ('wake', RID_B, seq))

    async def test_order_within_one_request_and_duplicates(self):
        with Renderer(self.ind):
            await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=30)
            await self.call(op='voice', state='listening', request_id=RID_A, ttl_s=30)
            self.assertEqual((await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=30))['error'], 'stale_request')
            await self.call(op='voice', state='thinking', request_id=RID_A, ttl_s=30)
            self.assertEqual((await self.call(op='voice', state='listening', request_id=RID_A, ttl_s=30))['error'], 'stale_request')
            self.assertEqual(await self.call(op='voice', state='thinking', request_id=RID_A, ttl_s=30, text='lights'), {'ok': True, 'visible': True},
                             'a transcript update of the same state is allowed')
            self.assertEqual(await self.call(op='voice', state='answered', request_id=RID_A, ttl_s=5), {'ok': True, 'visible': True})
            seq = self.ind.voice_seq
            self.assertEqual(await self.call(op='voice', state='answered', request_id=RID_A, ttl_s=5), {'ok': True, 'visible': True},
                             'duplicate is an idempotent keep-alive')
            self.assertEqual(self.ind.voice_seq, seq)
            self.assertEqual((await self.call(op='voice', state='error', request_id=RID_A, ttl_s=5))['error'], 'stale_request', 'final is final')
            self.assertEqual(await self.call(op='voice', state='idle', request_id=RID_A, ttl_s=2), {'ok': True, 'visible': True})
            self.assertEqual(await self.call(op='voice', state='idle', request_id=RID_A, ttl_s=2), {'ok': True, 'visible': False}, 'duplicate idle')
            self.assertEqual((await self.call(op='voice', state='wake', request_id=RID_A, ttl_s=30))['error'], 'stale_request', 'retired id')

    async def test_voice_level_coalesced_and_idle(self):
        rid = 'fedcba9876543210'
        with Renderer(self.ind):
            await self.call(op='voice', state='wake', request_id=rid, ttl_s=10)
            await self.call(op='voice', state='listening', request_id=rid, ttl_s=10, level=0.1)
            seq = self.ind.voice_seq
            for i in range(5):
                reply = await self.call(op='voice', state='listening', request_id=rid, ttl_s=10, level=0.2 + i / 10)
                self.assertTrue(reply['ok'])
            self.assertEqual(self.ind.voice_seq, seq, 'level updates do not need a new ACK')
            self.assertEqual(self.ind.feed()['voice']['level'], 0.1, 'within 100 ms the feed keeps the applied level')
            await asyncio.sleep(0.11)
            self.assertAlmostEqual(self.ind.feed()['voice']['level'], 0.6)
            self.assertEqual(await self.call(op='voice', state='idle', request_id=rid, ttl_s=1), {'ok': True, 'visible': True})
            self.assertEqual(self.ind.feed()['voice'], {'state': 'idle', 'request_id': None, 'text': None, 'level': None, 'seq': seq + 1})
        for bad in ({'state': 'thinking', 'level': 0.5}, {'state': 'listening', 'level': 1.5}, {'state': 'listening', 'level': True},
                    {'state': 'wake', 'text': 'a\nb'}, {'state': 'wake', 'text': 'x' * 201}, {'state': 'wake', 'ttl_s': 91},
                    {'state': 'wake', 'request_id': 'ABCDEF0123456789'}, {'state': 'shout'}):
            value = {'op': 'voice', 'state': 'wake', 'request_id': rid, 'ttl_s': 5, **bad}
            self.assertEqual(await self.call(**value), {'ok': False, 'error': 'invalid'}, bad)

    async def test_ack_shape_is_strict(self):
        for bad in ((1, 2, True, True), (1, 2, 'visible', 'shown'), (1, 2, 'shown', None), (1.0, 2, 'shown', 'shown'), (True, 2, 'shown', 'shown')):
            with self.assertRaises(I.IndicatorError, msg=bad):
                self.ind.acknowledge(*bad)

    async def test_rate_limits(self):
        codes = [(await self.call(op='release', lease_id='x'))['ok'] for _ in range(60)]
        self.assertIn(False, codes)
        self.assertEqual((await self.call(op='release', lease_id='x')).get('error'), 'rate_limited')
        self.ind.buckets.clear()
        replies = [await self.call(op='toast', slot='status', text='Listening', level='info', ttl_s=5) for _ in range(8)]
        self.assertEqual(sum(r['ok'] for r in replies), 6)
        self.assertEqual(replies[-1]['error'], 'rate_limited')
        self.assertEqual(self.toasts[0], ('status', 'Listening', 'info', 5))


class Socket(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.chmod(self.tmp.name, 0o750)
        self.path = Path(self.tmp.name) / 'wakeword.sock'
        self.ind = I.Indicator(awake=lambda: True)
        self.ind.ack_wait_s = 0.3

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_peer_credentials_and_unmodified_client(self):
        server = await I.serve(self.ind, self.path, allowed_uid=os.getuid())
        try:
            self.assertEqual(oct(os.stat(self.path).st_mode & 0o777), '0o660')
            client = client_mod.IndicatorClient(str(self.path), os.getuid())
            with Renderer(self.ind):
                lease_id, ttl = await asyncio.to_thread(client.lease, 'mic-listening', 30)
                self.assertEqual(ttl, I.LEASE_GRANT_S, 'the client accepts the short grant')
                self.assertEqual(await asyncio.to_thread(client.renew, lease_id, 30), I.LEASE_GRANT_S)
                await asyncio.to_thread(client.release, lease_id)
            with self.assertRaises(client_mod.IndicatorUnavailable):
                await asyncio.to_thread(client.lease, 'mic-listening', 30)
        finally:
            server.close()
            await server.wait_closed()
        server = await I.serve(self.ind, self.path, allowed_uid=os.getuid() + 1)
        try:
            def refused():
                with socket.socket(socket.AF_UNIX) as conn:
                    conn.settimeout(2)
                    conn.connect(str(self.path))
                    try:
                        conn.sendall(line(op='release', lease_id='a'))
                        return conn.recv(100)
                    except ConnectionResetError:
                        return b''
            self.assertEqual(await asyncio.to_thread(refused), b'', 'another uid gets no reply at all')
        finally:
            server.close()
            await server.wait_closed()

    async def test_oversized_and_trailing_lines_refused(self):
        server = await I.serve(self.ind, self.path, allowed_uid=os.getuid())
        try:
            def send(raw):
                with socket.socket(socket.AF_UNIX) as conn:
                    conn.settimeout(3)
                    conn.connect(str(self.path))
                    conn.sendall(raw)
                    data = b''
                    while not data.endswith(b'\n'):
                        chunk = conn.recv(4097)
                        if not chunk:
                            break
                        data += chunk
                    return data
            self.assertEqual(json.loads(await asyncio.to_thread(send, b'x' * 5000 + b'\n')), {'ok': False, 'error': 'invalid'})
            self.assertEqual(json.loads(await asyncio.to_thread(send, b'{"schema":1,"op":"release","lease_id":"a"}')), {'ok': False, 'error': 'invalid'})
        finally:
            server.close()
            await server.wait_closed()

    async def test_bind_refuses_untrusted_directory_and_foreign_files(self):
        self.path.write_text('not a socket')
        with self.assertRaises(I.IndicatorError):
            I.bind_socket(self.path)
        self.path.unlink()
        os.chmod(self.tmp.name, 0o777)
        with self.assertRaises(I.IndicatorError):
            I.bind_socket(self.path)


if __name__ == '__main__':
    unittest.main()
