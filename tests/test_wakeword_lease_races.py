"""Regressions for code-lulu's b5685bd follow-up review
(/fast-pool/projects/mirror-notes/code-lulu-reviews/wakeword-b5685bd/REVIEW.md):

P1 an expired lease cannot be revived by a renewal reply that was in flight across the old
   expiry; expiry fires on_lost independently of the blocked renewal and of any reader.
P1 a callback registered after loss runs (once); registration racing loss runs each
   callback exactly once.
Also: release vs. loss vs. registration orderings, and grants already expired on arrival.

Injected clock + fake (blocking) indicator only: no microphone, no adapter, no Mirror."""
import logging
import threading
import time
import unittest

from wakeword_support import HAVE_NUMPY

if HAVE_NUMPY:
    from lumenos_wakeword import indicator as I


def setUpModule():
    logging.getLogger('lumenos-wakeword').setLevel(logging.CRITICAL)


def tearDownModule():
    logging.getLogger('lumenos-wakeword').setLevel(logging.NOTSET)


class Clock:
    def __init__(self, now=100.0):
        self.now = now
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            return self.now

    def set(self, value):
        with self.lock:
            self.now = value


class BlockingIndicator:
    """Fake IndicatorClient: lease grants immediately; renew blocks until the test releases it."""

    def __init__(self, clock, lease_ttl=1, renew_ttl=5, lease_advance=0.0):
        self.clock, self.lease_ttl, self.renew_ttl, self.lease_advance = clock, lease_ttl, renew_ttl, lease_advance
        self.renew_started = threading.Event()
        self.renew_reply = threading.Event()
        self.renews = 0
        self.released = []

    def lease(self, kind, ttl_s):
        if self.lease_advance:
            self.clock.set(self.clock() + self.lease_advance)
        return 'L1', self.lease_ttl

    def renew(self, lease_id, ttl_s):
        self.renews += 1
        self.renew_started.set()
        self.renew_reply.wait(10)
        return self.renew_ttl

    def release(self, lease_id):
        self.released.append(lease_id)


def wait_for(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class LateRenewalCannotReviveTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(100.0)
        self.fake = BlockingIndicator(self.clock, lease_ttl=1, renew_ttl=5)
        self.lost = []
        # renew immediately (renew_every 0) so the renewal is in flight from t100
        self.lease = I.Lease(self.fake, 'mic-recording', ttl_s=5, renew_every_s=0.0, clock=self.clock,
                             on_lost=lambda: self.lost.append(self.clock()))
        self.lease.acquire()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.fake.renew_reply.set()
        self.lease.release()

    def test_expiry_fires_while_renewal_is_blocked_and_late_reply_is_discarded(self):
        self.assertTrue(self.fake.renew_started.wait(3), 'renewal never started')
        self.assertTrue(self.lease.valid())
        self.assertEqual(self.lease.expires, 101.0)
        self.clock.set(101.1)                    # old deadline passes, renewal still blocked
        # no reader polls valid(): only the watchdog may notice
        self.assertTrue(wait_for(lambda: self.lost), 'on_lost did not fire while the renewal was blocked')
        self.assertEqual(len(self.lost), 1)
        self.fake.renew_reply.set()              # grant5 arrives at t101.1
        self.assertTrue(wait_for(lambda: not self.lease.thread.is_alive()), 'renew thread did not exit')
        self.assertFalse(self.lease.valid(), 'late renewal revived an expired lease')
        self.assertEqual(self.lease.expires, 101.0, 'late renewal moved the expiry')
        self.assertEqual(len(self.lost), 1, 'on_lost must fire exactly once')
        self.assertEqual(self.fake.renews, 1, 'no further renewals after loss')

    def test_late_reply_loses_the_lease_on_the_renew_path_alone(self):
        # a lease whose watchdog never runs: the renewal path alone must refuse the late reply
        class NoWatchdog(I.Lease):
            def _watchdog_loop(self):
                return
        clock = Clock(100.0)
        fake = BlockingIndicator(clock, lease_ttl=1, renew_ttl=5)
        lost = []
        lease = NoWatchdog(fake, 'mic-recording', ttl_s=5, renew_every_s=0.0, clock=clock,
                           on_lost=lambda: lost.append(1)).acquire()
        try:
            self.assertTrue(fake.renew_started.wait(3))
            clock.set(101.1)
            self.assertEqual(lost, [])
            fake.renew_reply.set()
            self.assertTrue(wait_for(lambda: lost), 'late reply must lose the lease')
            self.assertFalse(lease.valid())
            self.assertEqual(lease.expires, 101.0)
            self.assertEqual(lost, [1])
        finally:
            lease.release()

    def test_lost_lease_cannot_be_reacquired_in_place(self):
        self.assertTrue(self.fake.renew_started.wait(3))
        self.clock.set(101.1)
        self.assertTrue(wait_for(lambda: self.lost))
        with self.assertRaises(RuntimeError):
            self.lease.acquire()                 # a new lease is a new Lease + fresh acquire
        self.assertFalse(self.lease.valid())


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class AcquireGrantExpiredTests(unittest.TestCase):
    def test_grant_expired_on_arrival_is_refused_and_released(self):
        clock = Clock(100.0)
        fake = BlockingIndicator(clock, lease_ttl=1, lease_advance=1.5)   # reply lands at t101.5
        lease = I.Lease(fake, 'mic-recording', ttl_s=5, clock=clock)
        with self.assertRaises(I.IndicatorUnavailable):
            lease.acquire()
        self.assertFalse(lease.valid())
        self.assertEqual(fake.released, ['L1'])
        self.assertIsNone(lease.thread)


def held_lease(clock=None):
    """Lease in the held state without threads (deterministic callback-ordering checks)."""
    clock = clock or Clock(100.0)
    fake = BlockingIndicator(clock)
    lease = I.Lease(fake, 'mic-recording', ttl_s=5, clock=clock)
    lease.lease_id, lease.granted, lease.expires, lease.lost = 'L1', 5, 105.0, False
    lease._acquired = True
    return lease, fake, clock


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class CallbackRegistrationTests(unittest.TestCase):
    def test_callback_added_after_loss_runs_once(self):
        lease, _, _ = held_lease()
        lease._fire_lost('test')
        calls = []
        lease.add_on_lost(lambda: calls.append('late'))
        self.assertEqual(calls, ['late'])
        lease._fire_lost('again')                # a second loss signal runs nothing again
        self.assertEqual(calls, ['late'])

    def test_callback_added_before_loss_runs_once(self):
        lease, _, _ = held_lease()
        calls = []
        lease.add_on_lost(lambda: calls.append('early'))
        lease._fire_lost('one')
        lease._fire_lost('two')
        lease.check_expiry()
        self.assertEqual(calls, ['early'])

    def test_callback_added_after_local_expiry_runs(self):
        lease, _, clock = held_lease()
        clock.set(106.0)                         # expired, but nothing has fired loss yet
        calls = []
        lease.add_on_lost(lambda: calls.append('x'))
        lease.check_expiry()
        self.assertEqual(calls, ['x'])

    def test_failing_callback_does_not_block_others(self):
        lease, _, _ = held_lease()
        calls = []

        def boom():
            raise RuntimeError('boom')
        lease.add_on_lost(boom)
        lease.add_on_lost(lambda: calls.append('ok'))
        lease._fire_lost('t')
        self.assertEqual(calls, ['ok'])

    def test_registration_concurrent_with_loss_runs_each_callback_exactly_once(self):
        for _ in range(50):
            lease, _, _ = held_lease()
            counts = [0] * 40
            lock = threading.Lock()
            go = threading.Barrier(41)

            def make(i):
                def cb():
                    with lock:
                        counts[i] += 1
                return cb

            def register(i):
                go.wait()
                lease.add_on_lost(make(i))

            threads = [threading.Thread(target=register, args=(i,)) for i in range(40)]
            for t in threads:
                t.start()
            go.wait()
            lease._fire_lost('race')
            for t in threads:
                t.join()
            self.assertEqual(counts, [1] * 40)

    def test_release_runs_pending_callbacks_once_before_the_adapter_release(self):
        lease, fake, _ = held_lease()
        order = []
        lease.add_on_lost(lambda: order.append(('cb', list(fake.released))))
        lease.release()
        self.assertEqual(order, [('cb', [])], 'capture must stop before the indicator is dropped')
        self.assertEqual(fake.released, ['L1'])
        lease._fire_lost('after release')        # loss after release runs nothing
        lease.release()                          # second release does not re-release
        self.assertEqual(len(order), 1)
        self.assertEqual(fake.released, ['L1'])
        late = []
        lease.add_on_lost(lambda: late.append(1))
        self.assertEqual(late, [1], 'a callback on a released lease runs immediately')

    def test_loss_then_release_does_not_rerun_callbacks(self):
        lease, fake, _ = held_lease()
        calls = []
        lease.add_on_lost(lambda: calls.append(1))
        lease._fire_lost('t')
        lease.release()
        self.assertEqual(calls, [1])
        self.assertEqual(fake.released, ['L1'])

    def test_release_concurrent_with_loss_runs_callback_exactly_once(self):
        for _ in range(100):
            lease, _, _ = held_lease()
            calls = []
            lock = threading.Lock()

            def cb():
                with lock:
                    calls.append(1)
            lease.add_on_lost(cb)
            go = threading.Barrier(2)

            def lose():
                go.wait()
                lease._fire_lost('race')
            t = threading.Thread(target=lose)
            t.start()
            go.wait()
            lease.release()
            t.join()
            self.assertEqual(calls, [1])
            self.assertFalse(lease.valid())


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class ReleaseDuringBlockedRenewalTests(unittest.TestCase):
    def test_reply_after_release_does_not_revive(self):
        clock = Clock(100.0)
        fake = BlockingIndicator(clock, lease_ttl=1, renew_ttl=5)
        lease = I.Lease(fake, 'mic-recording', ttl_s=5, renew_every_s=0.0, clock=clock).acquire()
        self.assertTrue(fake.renew_started.wait(3))
        releaser = threading.Thread(target=lease.release)
        releaser.start()
        self.assertTrue(wait_for(lambda: lease.released))
        fake.renew_reply.set()
        releaser.join(5)
        self.assertTrue(wait_for(lambda: not lease.thread.is_alive()))
        self.assertFalse(lease.valid())
        self.assertEqual(lease.expires, 101.0)
        self.assertEqual(fake.released, ['L1'])


class BlockingGrantIndicator(BlockingIndicator):
    """The initial lease request blocks until the test lets the grant through."""

    def __init__(self, clock, **kw):
        super().__init__(clock, **kw)
        self.lease_started = threading.Event()
        self.lease_reply = threading.Event()

    def lease(self, kind, ttl_s):
        self.lease_started.set()
        self.lease_reply.wait(10)
        return super().lease(kind, ttl_s)


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class AcquireVersusReleaseTests(unittest.TestCase):
    """code-lulu edb9400 nonblocking follow-up: acquire after release, and release racing an
    in-flight initial grant, must not return a Lease nor leave the server lease to its TTL."""

    def test_acquire_after_release_refused_without_a_request(self):
        clock = Clock(100.0)
        fake = BlockingIndicator(clock)
        lease = I.Lease(fake, 'mic-recording', ttl_s=5, clock=clock)
        lease.release()
        with self.assertRaisesRegex(RuntimeError, 'released'):
            lease.acquire()
        self.assertFalse(lease.valid())
        self.assertIsNone(lease.thread)
        self.assertEqual(fake.released, [])

    def test_release_during_in_flight_grant_discards_and_releases_it(self):
        clock = Clock(100.0)
        fake = BlockingGrantIndicator(clock, lease_ttl=5)
        lease = I.Lease(fake, 'mic-recording', ttl_s=5, clock=clock)
        lost = []
        lease.add_on_lost(lambda: lost.append(1))
        outcome = []

        def acquire():
            try:
                outcome.append(lease.acquire())
            except I.IndicatorUnavailable as exc:
                outcome.append(exc)
        worker = threading.Thread(target=acquire)
        worker.start()
        self.assertTrue(fake.lease_started.wait(3))
        lease.release()
        self.assertEqual(lost, [1], 'capture callbacks run on release')
        fake.lease_reply.set()
        worker.join(5)
        self.assertEqual(len(outcome), 1)
        self.assertIsInstance(outcome[0], I.IndicatorUnavailable)
        self.assertIn('released', str(outcome[0]))
        self.assertFalse(lease.valid())
        self.assertIsNone(lease.lease_id)
        self.assertIsNone(lease.thread)
        self.assertEqual(fake.released, ['L1'], 'the late grant is given back, not left to TTL')
        self.assertEqual(lost, [1])


if __name__ == '__main__':
    unittest.main()
