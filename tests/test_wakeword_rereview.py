"""Regressions for code-lulu's 8bfca31 follow-up review
(/fast-pool/projects/mirror-notes/code-lulu-reviews/wakeword-8bfca31/REVIEW.md):

P1 granted (not requested) lease duration drives expiry and renewal; renew replies are checked.
P1 lease loss terminates and reaps a capture child that is alive but silent, independently of
   the reader; collection stops capture on loss of its lease; listening requires a lease by default.
P2 strict replies (duplicate keys, unknown fields, trailing bytes) and one total deadline.

Fake adapters/children only: no microphone, no privilege, no Mirror."""
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from wakeword_support import HAVE_NUMPY

if HAVE_NUMPY:
    import numpy as np
    from lumenos_wakeword import config as C
    from lumenos_wakeword import indicator as I
    from lumenos_wakeword import net as N
    from lumenos_wakeword.audio import CaptureStopped, ProcessCapture
    from lumenos_wakeword.daemon import WakeWordService

CAP = {'backend': 'alsa', 'device': 'mic', 'rate': 48000, 'channels': 2, 'format': 'S32_LE', 'channel': 0}


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class ScriptedClient(I.IndicatorClient if HAVE_NUMPY else object):
    """IndicatorClient whose wire replies are scripted per op (exercises the real validation)."""

    def __init__(self, replies):
        self.replies, self.sent = replies, []
        self.path, self.peer_uid, self.timeout, self.clock = '/unused', 0, 2.0, time.monotonic

    def request(self, value):
        self.sent.append(value)
        reply = self.replies[value['op']]
        reply = reply(value) if callable(reply) else reply
        if reply.get('ok') is not True:
            raise I.IndicatorUnavailable('indicator refused: %s' % reply.get('error'))
        if set(reply) != I.REPLY_KEYS[value['op']]:
            raise I.IndicatorUnavailable('indicator reply fields invalid')
        return reply


class RawAdapter:
    """AF_UNIX server that answers every request with fixed raw bytes, optionally slowly."""

    def __init__(self, folder, raw, delay_per_byte=0.0):
        self.path = str(Path(folder) / 'raw.sock')
        self.raw, self.delay = raw, delay_per_byte
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        self.sock.listen(4)
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            try:
                conn.makefile('rb').readline(4096)
                if self.delay:
                    for b in self.raw:
                        conn.sendall(bytes([b]))
                        time.sleep(self.delay)
                else:
                    conn.sendall(self.raw)
            except OSError:
                pass
            finally:
                conn.close()

    def close(self):
        self.sock.close()


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class GrantedDurationTests(unittest.TestCase):
    def test_short_grant_bounds_expiry_and_renewal(self):
        # repro-lease-ttl.py: request 30, grant 5 -> invalid at 6, renew cadence <= 5/3
        clock = Clock()
        client = ScriptedClient({'lease': {'ok': True, 'lease_id': 'short-grant', 'ttl_s': 5},
                                 'release': {'ok': True}})
        lease = I.Lease(client, 'mic-recording', ttl_s=30, clock=clock)
        lease.stop.set()  # no background renewals in this deterministic check
        lease.lease_id, lease.granted = client.lease('mic-recording', 30)
        lease.expires, lease.lost = clock.now + lease.granted, False
        self.assertEqual(lease.expires, 105.0)
        self.assertLessEqual(lease.renew_every, 5 / 3.0)
        clock.now = 106
        self.assertFalse(lease.valid())

    def test_acquire_uses_grant_and_pre_request_time(self):
        clock = Clock()

        def grant(req):
            clock.now += 0.5  # time passes while the request is in flight
            return {'ok': True, 'lease_id': 'abc', 'ttl_s': 5}
        client = ScriptedClient({'lease': grant, 'renew': grant, 'release': {'ok': True}})
        lease = I.Lease(client, 'mic-recording', ttl_s=30, clock=clock, renew_every_s=1000).acquire()
        try:
            self.assertEqual(lease.expires, 105.0)       # from before the request, not 105.5
            self.assertEqual(lease.granted, 5)
        finally:
            lease.release()

    def test_grant_longer_than_requested_or_malformed_is_refused(self):
        bad = [{'ok': True, 'lease_id': 'a', 'ttl_s': 31}, {'ok': True, 'lease_id': 'a', 'ttl_s': 0},
               {'ok': True, 'lease_id': 'a', 'ttl_s': True}, {'ok': True, 'lease_id': 'a', 'ttl_s': 5.0},
               {'ok': True, 'lease_id': 'a', 'ttl_s': '5'}, {'ok': True, 'lease_id': '', 'ttl_s': 5},
               {'ok': True, 'lease_id': 'x' * 65, 'ttl_s': 5}, {'ok': True, 'lease_id': 'a b', 'ttl_s': 5},
               {'ok': True, 'lease_id': 7, 'ttl_s': 5}, {'ok': True, 'ttl_s': 5}, {'ok': True, 'lease_id': 'a'},
               {'ok': True, 'lease_id': 'a', 'ttl_s': 5, 'extra': 1}]
        for reply in bad:
            with self.subTest(reply=reply), self.assertRaises(I.IndicatorUnavailable):
                ScriptedClient({'lease': reply}).lease('mic-recording', 30)

    def test_renewal_must_name_the_same_lease_with_a_valid_grant(self):
        for reply in ({'ok': True, 'lease_id': 'other', 'ttl_s': 5}, {'ok': True, 'lease_id': 'abc'},
                      {'ok': True, 'lease_id': 'abc', 'ttl_s': 99}, {'ok': True, 'lease_id': 'abc', 'ttl_s': 5, 'x': 0}):
            with self.subTest(reply=reply), self.assertRaises(I.IndicatorUnavailable):
                ScriptedClient({'renew': reply}).renew('abc', 30)

    def test_shortened_renewal_is_honoured_and_mismatch_loses_the_lease(self):
        grants = iter([{'ok': True, 'lease_id': 'abc', 'ttl_s': 1}, {'ok': True, 'lease_id': 'WRONG', 'ttl_s': 1}])
        client = ScriptedClient({'lease': {'ok': True, 'lease_id': 'abc', 'ttl_s': 2},
                                 'renew': lambda req: next(grants), 'release': {'ok': True}})
        lost = threading.Event()
        lease = I.Lease(client, 'mic-recording', ttl_s=30, on_lost=lost.set).acquire()
        try:
            self.assertTrue(lost.wait(3), 'mismatched renewal must lose the lease')
            self.assertFalse(lease.valid())
            renews = [r for r in client.sent if r['op'] == 'renew']
            self.assertEqual(len(renews), 2)
        finally:
            lease.release()


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class StrictReplyAndDeadlineTests(unittest.TestCase):
    def client(self, d, raw, delay=0.0, timeout=2.0):
        adapter = RawAdapter(d, raw, delay)
        self.addCleanup(adapter.close)
        return I.IndicatorClient(adapter.path, os.getuid(), timeout=timeout)

    def test_duplicate_unknown_and_trailing_replies_refused(self):
        for raw in (b'{"ok":true,"ok":true}\n', b'{"ok":true,"lease_id":"a","ttl_s":5,"ttl_s":30}\n',
                    b'{"ok":true,"hint":1}\n', b'{"ok":true}\n{"ok":true}\n', b'{"ok":true}\nX',
                    b'{"ok":false}\n', b'{"ok":"yes"}\n', b'[true]\n', b'\xff\n'):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as d:
                op = 'lease' if b'lease_id' in raw else 'toast'
                with self.assertRaises(I.IndicatorUnavailable):
                    if op == 'lease':
                        self.client(d, raw).lease('mic-recording', 30)
                    else:
                        self.client(d, raw).toast('hi')

    def test_well_formed_reply_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.client(d, b'{"ok":true,"lease_id":"L1","ttl_s":5}\n').lease('mic-listening', 30), ('L1', 5))

    def test_slow_reply_cannot_exceed_the_total_deadline(self):
        with tempfile.TemporaryDirectory() as d:
            # each byte arrives well inside any per-read timeout, but the whole reply takes ~4 s
            client = self.client(d, b'{"ok":true,"lease_id":"L1","ttl_s":5}\n', delay=0.1, timeout=1.0)
            start = time.monotonic()
            with self.assertRaises(I.IndicatorUnavailable):
                client.lease('mic-recording', 30)
            self.assertLess(time.monotonic() - start, 1.5)


def silent_child(argv, **kwargs):
    """A live capture child that never writes a byte (the stalled-device case)."""
    return subprocess.Popen(['/bin/sleep', '60'], **kwargs)


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class StalledCaptureTests(unittest.TestCase):
    def test_lease_loss_terminates_a_silent_child_without_reader_help(self):
        # the reader is never given a cancel callback: only the lease's on_lost may stop it
        cap = ProcessCapture(CAP, popen=silent_child, stall_s=60)
        client = ScriptedClient({'lease': {'ok': True, 'lease_id': 'abc', 'ttl_s': 1},
                                 'renew': {'ok': False, 'error': 'lease_expired'}, 'release': {'ok': True}})
        lease = I.Lease(client, 'mic-recording', ttl_s=1,
                        on_lost=lambda: cap.close('protected indicator lost')).acquire()
        start = time.monotonic()
        try:
            with self.assertRaises(CaptureStopped):
                for _ in cap.frames():
                    self.fail('a silent child produced a frame')
            self.assertLess(time.monotonic() - start, 1.0 + 3.0)     # renew at 1/3 s + term/kill bound
            self.assertIsNotNone(cap.proc.poll(), 'capture child still running')
        finally:
            lease.release()
            if cap.proc.poll() is None:
                cap.proc.kill()
                cap.proc.wait()

    def test_cancel_is_polled_while_no_bytes_arrive(self):
        cap = ProcessCapture(CAP, popen=silent_child, poll_s=0.05, stall_s=60)
        deadline = time.monotonic() + 0.3
        try:
            with self.assertRaises(CaptureStopped):
                for _ in cap.frames(cancel=lambda: 'revoked' if time.monotonic() > deadline else None):
                    pass
            self.assertLess(time.monotonic() - deadline, 2.0)
            self.assertIsNotNone(cap.proc.poll())
        finally:
            cap.close()

    def test_silent_child_is_reported_as_stalled_and_reaped(self):
        cap = ProcessCapture(CAP, popen=silent_child, poll_s=0.05, stall_s=0.4)
        with self.assertRaisesRegex(EOFError, 'stalled'):
            for _ in cap.frames():
                pass
        self.assertIsNotNone(cap.proc.poll())

    def test_service_run_stops_and_reaps_on_listening_lease_loss(self):
        cfg = C.validate({})
        cap = ProcessCapture(CAP, popen=silent_child, stall_s=60)
        client = ScriptedClient({'lease': {'ok': True, 'lease_id': 'abc', 'ttl_s': 1},
                                 'renew': {'ok': False, 'error': 'indicator_not_visible'}, 'release': {'ok': True}})
        lease = I.Lease(client, 'mic-listening', ttl_s=1).acquire()

        class Engine:
            def process(self, f):
                return 0.0

            def reset(self):
                pass
        service = WakeWordService(cfg, Engine(), N.LogNotifier(), N.BridgeClient(cfg['bridge']), threaded=False)
        service.required_lease = lease
        start = time.monotonic()
        try:
            with self.assertRaises(I.IndicatorUnavailable):
                service.run(cap)
            self.assertLess(time.monotonic() - start, 4.0)
            self.assertIsNotNone(cap.proc.poll())
        finally:
            lease.release()
            cap.close()


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class ListeningRequiresLeaseTests(unittest.TestCase):
    def test_default_requires_the_protected_indicator(self):
        cfg = C.validate({})
        self.assertIs(cfg['indicator']['required_for_listening'], True)


if __name__ == '__main__':
    unittest.main()
