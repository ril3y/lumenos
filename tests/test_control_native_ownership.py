import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('native_test', ROOT / 'services/lumenos-control/server/native_ownership.py')
N = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(N)
BOOT = '01234567-89ab-cdef-0123-456789abcdef'


class Ownership(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.epochs = iter(['1' * 32, '2' * 32, '3' * 32, '4' * 32])
        self.n = N.NativeOwnership(boot=BOOT, generation='a' * 32,
                                   clock=lambda: self.now, epoch=lambda: next(self.epochs))
        self.binding = {'boot': BOOT, 'control_generation': 'a' * 32, 'own_epoch': 'b' * 32,
                        'run': 'app-' + 'c' * 32, 'instance': 'd' * 16}
        self.n.set_indicator(7, 'mic-listening')

    def begin(self):
        self.assertTrue(self.n.observe_dom(self.n.paint_epoch))
        return self.n.begin(self.binding)

    def receipt(self, **extra):
        return {**{k: self.binding[k] for k in ('run', 'instance', 'own_epoch')},
                'pseq': 1, 'pts_ns': int(self.now * 1e9), 'ind_seq': 7,
                'state': 'mic-listening', **extra}

    def retire(self, **extra):
        return self.n.retired(self.binding, children_reaped=True, inputs_closed=True,
                              native_retired=True, cog_active=extra.get('cog_active', True))

    def test_legacy_dom_works_elsewhere_but_cannot_authorize_takeover(self):
        self.assertFalse(self.n.observe_dom(None))
        with self.assertRaisesRegex(N.OwnershipError, 'native_epoch_unconfirmed'):
            self.n.begin(self.binding)
        self.n.observe_dom(self.n.paint_epoch)
        self.now += 2.01
        self.assertFalse(self.n.can_begin())

    def test_initial_kind_is_held_and_dom_cannot_prove_native(self):
        self.assertEqual(self.begin(), {'own_epoch': 'b' * 32, 'ind_seq': 7, 'state': 'mic-listening'})
        self.assertFalse(self.n.observe_dom(self.n.paint_epoch))
        self.assertFalse(self.n.visible())
        self.assertTrue(self.n.receipt(self.binding, self.receipt()))
        self.assertEqual(self.n.phase, 'native')

    def test_start_deadline_is_terminal_even_without_a_tick(self):
        self.begin()
        self.now += 2
        self.assertFalse(self.n.receipt(self.binding, self.receipt()))
        self.assertEqual(self.n.phase, 'retiring')
        self.assertTrue(self.n.tick())
        self.assertEqual(self.n.take_effects()[0]['op'], 'stop')

    def test_old_timestamp_does_not_refresh_a_lease(self):
        self.begin()
        r = self.receipt()
        self.assertTrue(self.n.receipt(self.binding, r))
        self.now += .51
        self.assertFalse(self.n.receipt(self.binding, r))
        self.assertEqual(self.n.phase, 'retiring')
        self.assertTrue(self.n.tick())
        self.assertFalse(self.n.tick())

    def test_fresh_frame_after_proof_expiry_cannot_resurrect(self):
        self.begin()
        self.n.receipt(self.binding, self.receipt())
        self.now += .51
        self.assertFalse(self.n.receipt(self.binding, self.receipt(pseq=2)))
        self.assertEqual(self.n.phase, 'retiring')

    def test_queued_old_kind_cannot_refresh_current_kind(self):
        self.begin()
        self.n.receipt(self.binding, self.receipt())
        self.n.set_indicator(8, 'mic-recording')
        self.now += .3
        self.assertFalse(self.n.receipt(self.binding, self.receipt(pseq=2)))
        self.now += .21
        self.assertTrue(self.n.tick())
        self.assertEqual(self.n.phase, 'retiring')

    def test_current_tag_restores_proof_before_expiry(self):
        self.begin()
        self.n.receipt(self.binding, self.receipt())
        self.n.set_indicator(8, 'mic-recording')
        self.now += .2
        self.assertTrue(self.n.receipt(self.binding, self.receipt(pseq=2, ind_seq=8, state='mic-recording')))
        effects = self.n.take_effects()
        self.assertEqual(effects[0]['op'], 'overlay')
        self.assertEqual(effects[0]['binding'], self.binding)

    def test_run_a_late_reply_does_not_change_run_b(self):
        self.begin()
        self.n.stop('stop')
        self.retire()
        self.n.observe_dom(self.n.paint_epoch)
        old = dict(self.binding)
        self.binding = {**self.binding, 'run': 'app-' + 'e' * 32, 'own_epoch': 'f' * 32}
        self.n.begin(self.binding)
        self.assertFalse(self.n.receipt(old, self.receipt()))
        self.assertFalse(self.n.retired(old, children_reaped=True, inputs_closed=True,
                                        native_retired=True, cog_active=True))
        self.assertEqual(self.n.phase, 'entering')

    def test_restoration_requires_native_retirement_and_fresh_paint_epoch(self):
        self.begin()
        old = self.n.paint_epoch
        self.n.stop('protected')
        with self.assertRaisesRegex(N.OwnershipError, 'native_retirement_unproven'):
            self.retire(cog_active=False)
        self.retire()
        self.assertNotEqual(old, self.n.paint_epoch)
        self.assertFalse(self.n.observe_dom(old))
        self.assertEqual(self.n.phase, 'restoring')
        self.assertTrue(self.n.observe_dom(self.n.paint_epoch))
        self.assertEqual(self.n.phase, 'software')

    def test_uncertain_retirement_quarantines_even_without_tick(self):
        self.begin()
        self.n.stop('stop')
        self.now += 10
        self.assertFalse(self.retire())
        self.assertEqual(self.n.phase, 'quarantined')
        self.assertFalse(self.n.observe_dom(self.n.paint_epoch))

    def test_malformed_and_future_proof_never_counts(self):
        for extra in ({'pseq': True}, {'pts_ns': float('inf')}, {'extra': 0}, {'pts_ns': int(101e9)}):
            with self.subTest(extra=extra):
                self.setUp()
                self.begin()
                self.assertFalse(self.n.receipt(self.binding, self.receipt(**extra)))
                self.assertEqual(self.n.phase, 'retiring')

    def test_bounded_effect_queue_stops_on_backpressure(self):
        self.begin()
        for seq in range(8, 40):
            self.n.set_indicator(seq, 'mic-recording')
        self.assertEqual(self.n.phase, 'retiring')
        self.assertLessEqual(len(self.n.take_effects()), 17)


class IndicatorHandoff(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('indicator_native_test', ROOT / 'services/lumenos-control/server/indicator.py')
        self.I = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.I)
        self.now = 100.0
        self.i = self.I.Indicator(clock=lambda: self.now, awake=lambda: True,
                                  boot=BOOT, generation='a' * 32)
        self.i.leases['held'] = {'kind': 'mic-listening', 'created': 99, 'expires': 104,
                                 'hold': 107.5, 'confirmed': True, 'revoked': False}
        self.i._refresh_kind()

    def ack(self, epoch=None):
        self.i.acknowledge(self.i.indicator_seq, self.i.voice_seq, 'shown',
                           'shown' if self.i.voice else 'cleared', epoch=epoch)

    def begin(self):
        self.ack(self.i.native.paint_epoch)
        return self.i.begin_native('app-' + 'b' * 32, 'c' * 16)['binding']

    def native(self, binding):
        return self.i.native_receipt(binding, {**{k: binding[k] for k in ('run', 'instance', 'own_epoch')},
                    'pseq': 1, 'pts_ns': int(self.now * 1e9),
                    'ind_seq': self.i.indicator_seq, 'state': 'mic-listening'})

    def test_old_renderer_keeps_software_mic_but_cannot_take_over(self):
        self.ack()
        self.assertTrue(self.i.indicator_visible())
        with self.assertRaisesRegex(self.I.IndicatorError, 'native_epoch_unconfirmed'):
            self.i.begin_native('app-' + 'b' * 32, 'c' * 16)

    def test_loss_revokes_and_queues_stop_in_the_same_step_with_held_glyph(self):
        binding = self.begin()
        self.assertTrue(self.native(binding))
        self.now += .51
        self.i.sweep()
        self.assertTrue(self.i.leases['held']['revoked'])
        self.assertEqual(self.i.native.take_effects()[0]['op'], 'stop')
        self.assertEqual(self.i.kind, 'mic-listening')
        self.ack(self.i.native.paint_epoch)
        self.assertFalse(self.i.indicator_visible(), 'late DOM proof cannot replace native proof')
        self.now = 107.49
        self.assertEqual(self.i.feed()['indicator']['kind'], 'mic-listening')
        self.now = 107.5
        self.assertIsNone(self.i.feed()['indicator']['kind'])

    def test_retirement_needs_fresh_epoch_and_never_revives_an_old_grant(self):
        binding = self.begin()
        self.native(binding)
        old = self.i.native.paint_epoch
        self.now += .51
        self.i.sweep()
        self.assertTrue(self.i.native_retired(binding, children_reaped=True, inputs_closed=True,
                                               native_retired=True, cog_active=True))
        self.ack(old)
        self.assertFalse(self.i.indicator_visible())
        self.ack(self.i.native.paint_epoch)
        self.assertTrue(self.i.indicator_visible())
        self.assertFalse(self.i.status()['capture_authorized'])

    def test_voice_preempts_before_its_dom_ack_can_count(self):
        binding = self.begin()
        self.native(binding)
        self.i._set_voice({'state': 'listening', 'request_id': 'd' * 16,
                            'expires': 110, 'text': None, 'level': None})
        self.ack(self.i.native.paint_epoch)
        self.assertFalse(self.i.voice_visible(self.i.voice_seq))
        self.assertTrue(self.i.leases['held']['revoked'])
        self.assertEqual(self.i.native.phase, 'retiring')

    def test_natural_video_end_revokes_capture_until_restoration(self):
        binding = self.begin()
        self.native(binding)
        self.assertTrue(self.i.native_retired(binding, children_reaped=True, inputs_closed=True,
                                               native_retired=True, cog_active=True))
        self.assertTrue(self.i.leases['held']['revoked'])
        self.assertEqual(self.i.native.phase, 'restoring')


if __name__ == '__main__':
    unittest.main()
