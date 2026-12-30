"""Host-only camera broker invariants. No camera, service, device or target command runs."""
import copy
from concurrent.futures import Future
import importlib.util
import json
import decimal
import os
from pathlib import Path
import signal
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'services/lumenos-camera-broker'
sys.path.insert(0, str(SOURCE))
import broker as B
import mp4 as M
import storage as S
import wire as W
import qualification as Q
sys.path.pop(0)

BOOT = '12345678-1234-1234-1234-123456789abc'
INSTALL, OWNER, DIGEST, GENERATION = 'a' * 32, 'b' * 64, 'c' * 64, 'd' * 32
CODEC = bytes.fromhex('0142c01effe100046742c01e01000268ce')
IDR = struct.pack('!I', 3) + b'\x65\x88\x84'
PFRAME = struct.pack('!I', 3) + b'\x41\x9a\x20'
JPEG = b'\xff\xd8camera-test\xff\xd9'
LIMITS = {'recordMaxS': 20, 'clipsMax': 2, 'capturesMB': 16, 'captureBytesMax': 1024 * 1024}


class Clock:
    def __init__(self):
        self.now = 100.0
    def __call__(self):
        return self.now
    def advance(self, seconds):
        self.now += seconds


def snapshot(clock, revision=1):
    return {'boot': BOOT, 'control_generation': GENERATION, 'revision': revision,
            'expires_ns': int((clock() + 5) * 1e9), 'privacy_gen': 1, 'camera_allowed': True,
            'owners': {OWNER: 'epoch-one'}, 'grants': {INSTALL: {'digest': DIGEST, 'revision': 1,
            'capabilities': ['camera:preview', 'camera:record'], 'exceptions': ['camera-without-indicator'],
            'limits': copy.deepcopy(LIMITS)}}}


class FakeAudit:
    def __init__(self):
        self.failed, self.fail, self.events = False, False, []
    def intent(self, event):
        self.events.append(event)
        if self.fail:
            raise B.CameraError('camera_audit_unavailable')
    def attempt(self, event):
        self.events.append(event)


class FakeWorker:
    def __init__(self, kind):
        self.kind, self.queue, self.signals = kind, [], []
        self.eof, self.code, self.closed = False, None, False
        self.pid = 987654
    def events(self):
        result, self.queue = self.queue, []
        return result
    def poll(self):
        return self.code
    def signal(self, value):
        self.signals.append(value)
        self.code, self.eof = (0 if value == signal.SIGUSR1 else -value), True
        if value == signal.SIGUSR1:
            self.queue.append(({'t': 'eos', 'payload_bytes': 0}, b''))
    def close(self):
        self.closed = True
    def source(self, clock, seq=1):
        self.queue.append(({'t': 'source', 'seq': seq, 'pts_ns': seq * 100000000,
                            'monotonic_ns': int(clock() * 1e9), 'payload_bytes': 0}, b''))
    def frame(self, pts=1):
        self.queue.append(({'t': 'jpeg', 'pts_ns': pts, 'payload_bytes': len(JPEG)}, JPEG))
    def record(self):
        self.queue.extend([({'t': 'codec', 'payload_bytes': len(CODEC)}, CODEC),
                           ({'t': 'packet', 'pts_ns': 0, 'payload_bytes': len(IDR)}, IDR)])


class Case(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock = Clock()
        self.catalog = S.Catalog(Path(self.temp.name) / 'state', clock=self.clock, free=lambda: 1 << 30)
        self.addCleanup(self.catalog.close)
        self.catalog.reconcile(True)
        self.audit, self.workers = FakeAudit(), []
        def factory(kind):
            worker = FakeWorker(kind)
            self.workers.append(worker)
            return worker
        self.broker = B.Broker(self.catalog, BOOT, qualified=True, clock=self.clock, worker_factory=factory, audit=self.audit)
        self.addCleanup(self.broker.close)
        self.broker.snapshot(snapshot(self.clock))

    def wait(self, predicate, seconds=1):
        end = time.monotonic() + seconds
        while not predicate():
            self.broker.tick()
            if time.monotonic() >= end:
                self.fail('condition did not settle: ' + repr(self.broker.status()))
            time.sleep(0.002)

    def allocate(self, kind='preview', seconds=None, action='e' * 32, lease=5):
        self.broker.prepare(action, kind, INSTALL, OWNER, 'epoch-one', seconds)
        return self.broker.open(action, lease)['session']

    def start(self, kind='preview', seconds=None):
        token = self.allocate(kind, seconds)
        self.broker.start(token)
        self.wait(lambda: bool(self.workers))
        return token, self.workers[-1]

    def fill(self, n=1, installation=INSTALL, size=128):
        rows = []
        for index in range(n):
            sid = ('%032x' % (index + 1))
            cid = ('%032x' % (index + 100))
            self.catalog.reserve(sid, installation, {**LIMITS, 'clipsMax': 50})
            part = self.catalog.root / 'pending' / (sid + '.mp4.part')
            part.write_bytes(b'x' * size)
            rows.append(self.catalog.publish(sid, cid, part, None, seconds=1, shorter=False,
                                             digest=DIGEST, grant_revision=1))
        return rows

    def request(self, op, **values):
        if op == 'pin.open':
            import secrets
            values.setdefault('request_id', secrets.token_hex(16))
            values.setdefault('request_expires_ns', int((self.clock() + 10) * 1e9))
        return self.broker.handle({'op': op, 'broker_instance': self.broker.instance, **values})

    def owner(self):
        return {'installation': INSTALL, 'owner_session_id': OWNER, 'owner_epoch': 'epoch-one'}


class AuthorityTests(Case):
    def test_enormous_numbers_are_typed_refusals(self):
        for value in (10 ** 400, float('inf'), float('nan'), True, '3'):
            with self.assertRaises(B.CameraError):
                self.broker.prepare('e' * 32, 'capture', INSTALL, OWNER, 'epoch-one', value)

    def test_late_abort_or_stop_for_a_never_stops_b(self):
        first, worker = self.start('capture', 2)
        worker.source(self.clock); worker.record()
        self.wait(lambda: self.broker.status()['session']['capture_ready'])
        self.broker.stop(first)
        self.wait(lambda: self.broker.live is None)
        capture = self.broker.status()['last']['capture']
        second = self.allocate('preview', action='f' * 32)
        self.broker.start(second)
        self.wait(lambda: len(self.workers) == 2)
        self.assertEqual(self.broker.stop(first)['state'], 'terminal')
        self.broker.abort(first)
        self.wait(lambda: not self.broker.cleanup)
        self.assertEqual(self.broker.live['id'], second)
        self.assertEqual(self.broker.live['state'], 'preview')
        self.assertFalse(self.workers[1].signals)
        self.assertFalse(self.catalog.path(capture).exists())

    def test_finalization_timeout_never_exposes_a_late_published_file(self):
        token, worker = self.start('capture', 2)
        worker.source(self.clock); worker.record()
        self.wait(lambda: self.broker.status()['session']['capture_ready'])
        published, release = threading.Event(), threading.Event()
        original = self.catalog.publish
        def hold(*args, **kw):
            result = original(*args, **kw)
            published.set(); release.wait(1)
            return result
        with mock.patch.object(self.catalog, 'publish', hold):
            self.broker.stop(token)
            self.wait(lambda: published.is_set())
            self.clock.advance(3.1)
            result, _ = self.request('list', **self.owner())
            self.assertFalse(result['captures'])
            release.set()
            self.wait(lambda: self.broker.live is None)
        self.assertIsNone(self.broker.status()['last']['capture'])
        self.assertFalse(self.catalog.list(INSTALL))

    def test_expired_action_request_cannot_be_reminted_by_retry(self):
        expires = int((self.clock() + 10) * 1e9)
        self.broker.prepare('e' * 32, 'preview', INSTALL, OWNER, 'epoch-one', expires_ns=expires)
        self.clock.advance(11)
        self.broker.snapshot(snapshot(self.clock, 2))
        with self.assertRaisesRegex(B.CameraError, 'action_expired'):
            self.broker.prepare('e' * 32, 'preview', INSTALL, OWNER, 'epoch-one', expires_ns=expires)

    def test_every_ipc_op_checks_broker_instance_and_exact_fields(self):
        with self.assertRaisesRegex(B.CameraError, 'broker_changed'):
            self.broker.handle({'op': 'stop', 'broker_instance': '0' * 32, 'session': '1' * 32})
        with self.assertRaisesRegex(B.CameraError, 'fields_invalid'):
            self.request('prepare', action_id='e' * 32, kind='preview', installation=INSTALL,
                         owner_session_id=OWNER, owner_epoch='epoch-one', seconds=None, device='/dev/video0')

    def test_other_process_in_cgroup_prevents_worker_launch(self):
        self.broker.cgroup_members = lambda: {os.getpid(), 987655}
        token = self.allocate()
        self.broker.start(token)
        self.wait(lambda: self.broker.live is None)
        self.assertFalse(self.workers)

    def test_stop_and_watchdog_never_wait_on_metadata_io_lock(self):
        blocked, release = threading.Event(), threading.Event()
        original = self.catalog._save
        def hold():
            blocked.set(); release.wait(1); original()
        with mock.patch.object(self.catalog, '_save', hold):
            token = self.allocate('capture', 1)
            self.broker.start(token)
            self.assertTrue(blocked.wait(0.5))
            begin = time.monotonic()
            self.broker.stop(token)
            self.broker.tick()
            self.assertLess(time.monotonic() - begin, 0.1)
            self.assertFalse(self.workers)
            release.set()
            self.wait(lambda: self.broker.live is None)

    def test_privacy_block_stops_sensor_while_sample_write_is_blocked(self):
        token, worker = self.start('capture', 2)
        worker.source(self.clock); worker.record()
        self.wait(lambda: self.broker.status()['session']['capture_ready'])
        blocked, release = threading.Event(), threading.Event()
        raw = self.broker.live['recorder'].raw
        original = raw.write
        def hold(data):
            blocked.set(); release.wait(1); original(data)
        with mock.patch.object(raw, 'write', hold):
            worker.queue.append(({'t': 'packet', 'pts_ns': 100000000, 'payload_bytes': len(PFRAME)}, PFRAME))
            self.broker.tick()
            self.assertTrue(blocked.wait(0.5))
            value = snapshot(self.clock, 2); value['privacy_gen'] += 1; value['camera_allowed'] = False
            begin = time.monotonic()
            self.broker.snapshot(value); self.broker.tick()
            self.assertLess(time.monotonic() - begin, 0.1)
            self.assertIn(signal.SIGTERM, worker.signals)
            release.set()
            self.wait(lambda: self.broker.live is None)
        self.assertFalse(self.catalog.list(INSTALL))

    def test_post_stop_audit_error_cannot_hide_retirement(self):
        token, worker = self.start()
        with mock.patch.object(self.audit, 'attempt', side_effect=OSError('full')):
            self.broker.stop(token)
            self.wait(lambda: self.broker.live is None)
        self.assertTrue(worker.closed)

    def test_default_deny_and_qualification_gate(self):
        blank = B.Authority(BOOT, self.clock)
        with self.assertRaisesRegex(B.CameraError, 'authority_expired'):
            blank.binding(INSTALL, OWNER, 'epoch-one', acquisition=True)
        self.broker.qualified = False
        token = self.allocate()
        with self.assertRaisesRegex(B.CameraError, 'unqualified'):
            self.broker.start(token)
        self.assertFalse(self.workers)

    def test_snapshot_replay_never_refreshes_deadline(self):
        value = snapshot(self.clock)
        before = self.broker.authority.value['expires_ns']
        self.clock.advance(1)
        self.broker.snapshot(value)
        self.assertEqual(self.broker.authority.value['expires_ns'], before)
        wrong = copy.deepcopy(value); wrong['expires_ns'] += 1
        with self.assertRaisesRegex(B.CameraError, 'conflict'):
            self.broker.snapshot(wrong)
        wrong = snapshot(self.clock, 0)
        with self.assertRaises(B.CameraError):
            self.broker.snapshot(wrong)

    def test_control_generation_fences_and_cannot_be_replayed(self):
        token, worker = self.start()
        value = snapshot(self.clock, 2); value['control_generation'] = 'f' * 32
        self.broker.snapshot(value)
        self.assertEqual(self.broker.live['state'], 'stopping')
        self.broker.tick()
        self.assertIn(signal.SIGTERM, worker.signals)
        old = snapshot(self.clock, 3)
        with self.assertRaisesRegex(B.CameraError, 'stale'):
            self.broker.snapshot(old)

    def test_same_authority_heartbeat_preserves_actions(self):
        self.broker.prepare('e' * 32, 'preview', INSTALL, OWNER, 'epoch-one')
        self.clock.advance(0.1)
        self.broker.snapshot(snapshot(self.clock, 2))
        self.assertEqual(self.broker.open('e' * 32, 3)['state'], 'allocated')

    def test_open_allocates_no_worker_no_audit_no_reservation(self):
        token = self.allocate('capture', 2)
        self.assertEqual(self.broker.status()['session']['session'], token)
        self.assertFalse(self.workers or self.audit.events or self.catalog.reservations)

    def test_owner_epoch_grant_and_exception_are_positive_checks(self):
        value = snapshot(self.clock, 2); value['grants'][INSTALL]['exceptions'] = []
        self.broker.snapshot(value)
        with self.assertRaisesRegex(B.CameraError, 'indicator_unavailable'):
            self.allocate()
        value = snapshot(self.clock, 3); value['owners'] = {}
        self.broker.snapshot(value)
        with self.assertRaisesRegex(B.CameraError, 'owner_expired'):
            self.allocate()

    def test_audit_failure_starts_nothing_and_releases_reservation(self):
        self.audit.fail = True
        token = self.allocate('capture', 1)
        self.broker.start(token)
        self.wait(lambda: self.broker.live is None)
        self.assertFalse(self.workers or self.catalog.reservations)
        self.assertFalse(list((self.catalog.root / 'pending').iterdir()))

    def test_one_producer_including_allocated_and_stopping(self):
        token, worker = self.start()
        self.broker.prepare('f' * 32, 'preview', INSTALL, OWNER, 'epoch-one')
        with self.assertRaisesRegex(B.CameraError, 'busy'):
            self.broker.open('f' * 32, 3)
        self.broker.stop(token)
        with self.assertRaisesRegex(B.CameraError, 'retiring'):
            self.broker.open('f' * 32, 3)

    def test_lapsed_renew_is_terminal_without_poll(self):
        token, worker = self.start()
        self.clock.advance(5)
        with self.assertRaisesRegex(B.CameraError, 'lease_expired'):
            self.broker.renew(token, 5)
        self.broker.tick()
        self.assertIn(signal.SIGTERM, worker.signals)
        self.wait(lambda: self.broker.live is None)
        self.assertIsNone(self.broker.status()['last']['capture'])

    def test_stop_does_not_need_current_authority_or_audit(self):
        token, worker = self.start()
        self.audit.fail = True
        self.broker.authority.value = None
        started = time.monotonic()
        self.broker.stop(token)
        self.assertLess(time.monotonic() - started, 0.1)
        self.wait(lambda: self.broker.live is None)
        self.assertTrue(worker.closed)

    def test_expired_authority_stops_even_with_live_camera_lease(self):
        token, worker = self.start()
        self.clock.advance(4)
        self.broker.renew(token, 5)
        self.clock.advance(1.1)
        self.broker.tick()
        self.assertIn(signal.SIGTERM, worker.signals)

    def test_expired_authority_stops_with_fresh_frames_and_unexpired_camera_lease(self):
        token, worker = self.start()
        for seq in range(1, 9):
            self.clock.advance(0.5)
            worker.source(self.clock, seq); worker.frame(seq); self.broker.tick()
        self.broker.renew(token, 5)
        self.clock.advance(0.9)
        worker.source(self.clock, 9); worker.frame(9); self.broker.tick()
        self.clock.advance(0.2)
        worker.source(self.clock, 10); worker.frame(10)
        self.assertLess(self.clock() - self.broker.live['last_source'], B.SOURCE_STALL)
        self.assertLess(self.clock(), self.broker.live['lease_end'])
        self.broker.tick()
        self.assertIn(signal.SIGTERM, worker.signals)
        self.assertEqual(self.broker.live['reason'], 'lease_or_authority_expired')

    def test_privacy_block_then_reallow_between_heartbeats_fences_the_old_session(self):
        token, worker = self.start()
        worker.source(self.clock); worker.frame(); self.broker.tick()
        # Both durable privacy transitions happened between snapshot deliveries.
        # Allowed is true again, but this is not the original acquisition grant.
        value = snapshot(self.clock, 2)
        value['privacy_gen'] += 2
        self.broker.snapshot(value)
        self.assertEqual(self.broker.live['state'], 'stopping')
        self.broker.tick()
        self.assertIn(signal.SIGTERM, worker.signals)

    def test_authority_window_has_an_exact_five_second_upper_bound(self):
        for extra in (5_000_000_000, 5_000_000_001, 60_000_000_000):
            with self.subTest(extra=extra):
                authority = B.Authority(BOOT, self.clock)
                value = snapshot(self.clock)
                value['expires_ns'] = int(self.clock() * 1e9) + extra
                if extra == 5_000_000_000:
                    self.assertTrue(authority.replace(value))
                else:
                    with self.assertRaisesRegex(B.CameraError, 'authority_expired'):
                        authority.replace(value)
                    self.assertIsNone(authority.value)

    def test_open_and_renew_refuse_a_lease_above_five_seconds(self):
        self.broker.prepare('e' * 32, 'preview', INSTALL, OWNER, 'epoch-one')
        with self.assertRaisesRegex(B.CameraError, 'number_invalid'):
            self.broker.open('e' * 32, 5.000000001)
        self.assertIsNone(self.broker.live)
        self.assertFalse(self.workers)
        token = self.broker.open('e' * 32, 5)['session']
        before = self.broker.live['lease_end']
        with self.assertRaisesRegex(B.CameraError, 'number_invalid'):
            self.broker.renew(token, 5.000000001)
        self.assertEqual(self.broker.live['lease_end'], before)

    def test_source_time_stall_stops_without_a_repeated_pts_or_expired_authority(self):
        token, worker = self.start()
        worker.source(self.clock); worker.frame(); self.broker.tick()
        self.clock.advance(B.SOURCE_STALL + 0.001)
        self.assertLess(self.clock(), self.broker.live['lease_end'])
        self.assertLess(int(self.clock() * 1e9), self.broker.authority.value['expires_ns'])
        self.broker.tick()
        self.assertIn(signal.SIGTERM, worker.signals)
        self.assertEqual(self.broker.live['reason'], 'camera_source_stalled')

    def test_source_stall_and_repeated_pts_stop_preview(self):
        token, worker = self.start()
        worker.source(self.clock)
        worker.frame()
        self.broker.tick()
        worker.source(self.clock, 1)
        self.broker.tick()
        self.assertNotEqual(self.broker.live['state'], 'preview')

    def test_preview_never_serves_same_frame_twice(self):
        token, worker = self.start()
        worker.source(self.clock); worker.frame()
        self.broker.tick()
        header, data = self.broker.frame(token, OWNER, 'epoch-one', 0)
        self.assertEqual(data, JPEG)
        with self.assertRaisesRegex(B.CameraError, 'unavailable'):
            self.broker.frame(token, OWNER, 'epoch-one', header['seq'])
        with self.assertRaisesRegex(B.CameraError, 'owner_expired'):
            self.broker.frame(token, '0' * 64, 'epoch-one', 0)

    def test_capture_ready_requires_written_new_frame(self):
        token, worker = self.start('capture', 1)
        self.assertFalse(self.broker.status()['session']['capture_ready'])
        worker.source(self.clock); worker.record()
        self.wait(lambda: self.broker.status()['session']['capture_ready'])
        self.broker.stop(token)
        self.assertFalse(self.broker.status()['session']['capture_ready'])
        self.wait(lambda: self.broker.live is None)
        capture = self.broker.status()['last']['capture']
        self.assertTrue(capture['shorter'])
        M.validate(self.catalog.path(capture), LIMITS['captureBytesMax'])

    def test_time_cap_sends_eos_without_accepting_late_samples(self):
        token, worker = self.start('capture', 1)
        worker.source(self.clock); worker.record()
        self.wait(lambda: self.broker.status()['session']['capture_ready'])
        self.broker.renew(token, 5)
        self.clock.advance(1)
        worker.queue.append(({'t': 'packet', 'pts_ns': 1000000, 'payload_bytes': len(PFRAME)}, PFRAME))
        self.broker.tick()
        self.assertIn(signal.SIGUSR1, worker.signals)
        self.wait(lambda: self.broker.live is None)
        capture = self.broker.status()['last']['capture']
        self.assertFalse(capture['shorter'])
        self.assertAlmostEqual(capture['seconds'], 1 / 15)

    def test_preview_to_record_reaps_before_new_worker(self):
        token, preview = self.start()
        self.broker.prepare('f' * 32, 'capture', INSTALL, OWNER, 'epoch-one', 2)
        self.broker.transition(token, 'f' * 32, 2)
        self.wait(lambda: len(self.workers) == 2)
        self.assertTrue(preview.closed)
        self.assertEqual(self.workers[1].kind, 'capture')
        self.assertEqual(len(self.audit.events), 2)


class StorageTests(Case):
    def test_inflight_read_is_denied_and_tombstone_stays_charged_until_it_finishes(self):
        row = self.fill(size=1000)[0]
        pin = self.catalog.pin_open(INSTALL, row['id'], OWNER)
        fd = self.catalog.pins[pin['pin']]['fd']
        blocked, release, results = threading.Event(), threading.Event(), []
        original = os.pread
        def hold(*args):
            blocked.set(); release.wait(1); return original(*args)
        def reader():
            try:
                results.append(self.catalog.read(pin['pin'], OWNER, 0, 100))
            except BaseException as exc:
                results.append(exc)
        with mock.patch.object(S.os, 'pread', hold):
            thread = threading.Thread(target=reader); thread.start()
            self.assertTrue(blocked.wait(0.5))
            self.catalog.erase(INSTALL, row['id'])
            self.assertEqual(self.catalog.usage(INSTALL), 1000)
            release.set(); thread.join(1)
        self.assertIsInstance(results[0], S.StorageError)
        self.assertEqual(self.catalog.usage(INSTALL), 0)
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_completed_commit_journal_recovers_after_real_child_crash(self):
        self.catalog.close()
        state = Path(self.temp.name) / 'state'
        script = r'''
import sys,os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import storage,mp4
root=Path(sys.argv[2]); c=storage.Catalog(root,free=lambda:1<<30); c.reconcile(True)
limits={'recordMaxS':20,'clipsMax':2,'capturesMB':16,'captureBytesMax':1048576}
s='e'*32;c.reserve(s,'a'*32,limits)
r=mp4.Recorder(root/'pending'/(s+'.mdat.part'),root/'pending'/(s+'.mp4.part'),1048576)
r.set_codec(bytes.fromhex('0142c01effe100046742c01e01000268ce'))
r.sample(bytes.fromhex('00000003658884'),0);r.finish()
c._save=lambda:os._exit(55)
c.publish(s,'f'*32,r.final_part,None,seconds=r.seconds,shorter=False,digest='c'*64,grant_revision=1)
'''
        result = subprocess.run([sys.executable, '-I', '-c', script, str(SOURCE), str(state)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
        self.assertEqual(result.returncode, 55, result.stderr)
        recovered = S.Catalog(state, clock=self.clock, free=lambda: 1 << 30)
        self.addCleanup(recovered.close)
        recovered.reconcile(True)
        rows = recovered.list(INSTALL)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['seq'], 1)
        M.validate(recovered.path(rows[0]), LIMITS['captureBytesMax'])
        self.assertFalse(list((state / 'pending').iterdir()))

    def test_duplicate_pin_open_reuses_fd_without_refreshing_idle_expiry(self):
        row = self.fill()[0]
        params = {**self.owner(), 'capture_id': row['id'], 'asset': 'clip', 'request_id': 'f' * 32,
                  'request_expires_ns': int((self.clock() + 10) * 1e9)}
        one, _ = self.request('pin.open', **params)
        expiry = self.catalog.pins[one['pin']]['expiry']
        self.clock.advance(1)
        self.broker.snapshot(snapshot(self.clock, 2))
        two, _ = self.request('pin.open', **params)
        self.assertEqual(one, two)
        self.assertEqual(len(self.catalog.pins), 1)
        self.assertEqual(self.catalog.pins[one['pin']]['expiry'], expiry)
        self.clock.advance(9)
        self.broker.snapshot(snapshot(self.clock, 3))
        with self.assertRaisesRegex(B.CameraError, 'pin_request_expired'):
            self.request('pin.open', **params)

    def test_authority_projection_omission_does_not_erase_retained_files(self):
        row = self.fill()[0]
        value = snapshot(self.clock, 2); value['grants'] = {}
        self.broker.snapshot(value)
        self.broker.tick()
        self.assertTrue(self.catalog.path(row).exists())
        self.broker.snapshot(snapshot(self.clock, 3))
        result, _ = self.request('list', **self.owner())
        self.assertEqual(len(result['captures']), 1)

    def test_included_grant_update_physically_deletes_old_capture_and_poster(self):
        row = self.fill()[0]
        path = self.catalog.path(row)
        poster = self.catalog.path(row, 'poster')
        poster.write_bytes(JPEG)
        self.catalog.rows[INSTALL + '.' + row['id']].update(poster_present=True, poster_bytes=len(JPEG))
        self.catalog._save()
        self.assertTrue(path.exists() and poster.exists())
        value = snapshot(self.clock, 2)
        value['grants'][INSTALL]['revision'] = 2
        value['grants'][INSTALL]['digest'] = 'f' * 64
        self.broker.snapshot(value)
        self.assertIn(INSTALL, self.broker.denied_installations)
        self.assertTrue(any(t['installation'] == INSTALL for t in self.broker.cleanup))
        self.wait(lambda: not self.broker.cleanup)
        self.assertFalse(path.exists() or poster.exists())
        self.assertNotIn(INSTALL, self.broker.denied_installations)
        self.assertFalse(self.catalog.list(INSTALL))

    def test_busy_cleanup_refuses_whole_authority_replacement_then_retries_all_installs(self):
        other = 'f' * 32
        first = self.fill()[0]
        second = self.fill(installation=other)[0]
        initial = snapshot(self.clock, 2)
        initial['grants'][other] = copy.deepcopy(initial['grants'][INSTALL])
        self.broker.snapshot(initial)
        # Fifteen distinct pending jobs leave room for only one of two deletions.
        for index in range(15):
            self.broker._cleanup_task('%032x' % (index + 1))
        old = copy.deepcopy(self.broker.authority.value)
        old_floor = dict(self.broker.authority.grant_floors)
        old_retired = set(self.broker.authority.retired_generations)
        self.clock.advance(0.1)
        updated = copy.deepcopy(initial)
        updated['revision'] += 1
        updated['control_generation'] = 'e' * 32
        updated['expires_ns'] = int((self.clock() + 5) * 1e9)
        for grant in updated['grants'].values():
            grant['revision'] += 1
        with self.assertRaisesRegex(B.CameraError, 'cleanup_busy'):
            self.broker.snapshot(updated)
        self.assertEqual(self.broker.authority.value, old)
        self.assertEqual(self.broker.authority.grant_floors, old_floor)
        self.assertEqual(self.broker.authority.retired_generations, old_retired)
        self.assertEqual(len(self.broker.cleanup), 15)
        self.assertFalse(self.broker.denied_installations)
        self.assertTrue(self.catalog.path(first).exists() and self.catalog.path(second).exists())
        self.wait(lambda: not self.broker.cleanup)
        self.broker.snapshot(updated)
        self.assertEqual({t['installation'] for t in self.broker.cleanup}, {INSTALL, other})
        self.wait(lambda: not self.broker.cleanup)
        self.assertFalse(self.catalog.path(first).exists() or self.catalog.path(second).exists())

    def test_cleanup_preflight_counts_an_already_queued_install_only_once(self):
        self.fill()
        self.broker._cleanup_task(INSTALL)
        for index in range(15):
            self.broker._cleanup_task('%032x' % (index + 1))
        value = snapshot(self.clock, 2)
        value['grants'][INSTALL]['revision'] += 1
        self.broker.snapshot(value)
        self.assertEqual(len(self.broker.cleanup), 16)
        self.assertEqual(sum(row['installation'] == INSTALL for row in self.broker.cleanup), 1)
        self.assertEqual(self.broker.authority.value['revision'], 2)

    def test_new_grant_cannot_read_a_capture_from_an_earlier_revision(self):
        row = self.fill()[0]
        value = snapshot(self.clock, 2); value['grants'] = {}
        self.broker.snapshot(value)
        value = snapshot(self.clock, 3); value['grants'][INSTALL]['revision'] = 2
        self.broker.snapshot(value)
        result, _ = self.request('list', **self.owner())
        self.assertFalse(result['captures'])
        with self.assertRaisesRegex(B.CameraError, 'grant_stale'):
            self.request('pin.open', **self.owner(), capture_id=row['id'], asset='clip')
        self.assertFalse(self.catalog.pins)
        self.assertTrue(self.catalog.path(row).exists(), 'projection omission alone never authorizes deletion')
        self.request('revoke', installation=INSTALL)
        self.wait(lambda: not self.broker.cleanup)
        self.assertFalse(self.catalog.path(row).exists(), 'update adapter must explicitly revoke even an omitted installation')

    def test_revoke_during_read_denies_result_before_reply(self):
        row = self.fill()[0]
        pin, _ = self.request('pin.open', **self.owner(), capture_id=row['id'], asset='clip')
        read_done, release = threading.Event(), threading.Event()
        original, result = self.catalog.read, []
        def hold(*args):
            data = original(*args); read_done.set(); release.wait(1); return data
        def reader():
            try:
                result.append(self.request('read', **self.owner(), pin=pin['pin'], offset=0, length=100))
            except BaseException as exc:
                result.append(exc)
        with mock.patch.object(self.catalog, 'read', hold):
            thread = threading.Thread(target=reader); thread.start()
            self.assertTrue(read_done.wait(0.5))
            self.request('revoke', installation=INSTALL)
            release.set(); thread.join(1)
        self.assertEqual(len(result), 1)
        self.assertIsInstance(result[0], B.CameraError)

    def test_publish_catalog_failure_discards_file_and_never_reports_capture(self):
        token, worker = self.start('capture', 2)
        worker.source(self.clock); worker.record()
        self.wait(lambda: self.broker.status()['session']['capture_ready'])
        with mock.patch.object(self.catalog, '_save', side_effect=OSError('disk full')):
            self.broker.stop(token)
            self.wait(lambda: self.broker.live['state'] == 'uncertain')
        self.assertFalse(self.catalog.list(INSTALL))
        self.assertFalse(list((self.catalog.root / 'captures' / INSTALL).glob('*.mp4')))

    def test_pin_expiry_does_not_wait_on_catalog_fsync_lock(self):
        row = self.fill()[0]
        self.catalog.pin_open(INSTALL, row['id'], OWNER)
        blocked, release = threading.Event(), threading.Event()
        def metadata():
            with self.catalog.lock:
                blocked.set(); release.wait(1)
        thread = threading.Thread(target=metadata); thread.start()
        self.assertTrue(blocked.wait(0.5))
        self.clock.advance(10)
        begin = time.monotonic(); self.broker.tick()
        self.assertLess(time.monotonic() - begin, 0.1)
        self.assertFalse(self.catalog.pins)
        release.set(); thread.join(1)

    def test_listing_pages_fit_the_real_framing_header(self):
        self.fill(12)
        first, _ = self.request('list', **self.owner())
        self.assertEqual(len(first['captures']), 8)
        self.assertTrue(first['next_before'])
        W.encode({'ok': True, 'result': first})
        second, _ = self.request('list', **self.owner(), before=first['next_before'])
        self.assertEqual(len(second['captures']), 4)
        self.assertIsNone(second['next_before'])

    def test_pin_idle_expiry_checked_before_extend(self):
        row = self.fill()[0]
        pin = self.catalog.pin_open(INSTALL, row['id'], (OWNER, 'epoch-one'))
        self.clock.advance(10)
        with self.assertRaisesRegex(S.StorageError, 'pin_expired'):
            self.catalog.read(pin['pin'], (OWNER, 'epoch-one'), 0, 1)
        self.assertFalse(self.catalog.pins)

    def test_pin_concurrency_and_bounded_reads(self):
        row = self.fill()[0]
        for _ in range(2):
            self.catalog.pin_open(INSTALL, row['id'], OWNER)
        with self.assertRaisesRegex(S.StorageError, 'pin_busy'):
            self.catalog.pin_open(INSTALL, row['id'], OWNER)
        token = next(iter(self.catalog.pins))
        with self.assertRaisesRegex(S.StorageError, 'read_range'):
            self.catalog.read(token, OWNER, 0, 65537)

    def test_pinned_rolloff_is_charged_until_last_pin_close(self):
        row = self.fill(size=1000)[0]
        one = self.catalog.pin_open(INSTALL, row['id'], OWNER)
        two = self.catalog.pin_open(INSTALL, row['id'], OWNER)
        self.catalog.reserve('f' * 32, INSTALL, {**LIMITS, 'clipsMax': 1})
        self.assertFalse(self.catalog.list(INSTALL))
        self.assertEqual(self.catalog.usage(INSTALL), 1000 + 2 * LIMITS['captureBytesMax'] + M.POSTER_MAX + S.COMMIT_RESERVE)
        self.catalog.release('f' * 32)
        self.catalog.pin_close(one['pin'])
        self.assertEqual(self.catalog.usage(INSTALL), 1000)
        self.catalog.pin_close(two['pin'])
        self.assertEqual(self.catalog.usage(INSTALL), 0)

    def test_retained_reads_work_while_camera_blocked(self):
        row = self.fill()[0]
        value = snapshot(self.clock, 2); value['camera_allowed'] = False; value['privacy_gen'] += 1
        self.broker.snapshot(value)
        pin, _ = self.request('pin.open', **self.owner(), capture_id=row['id'], asset='clip')
        meta, data = self.request('read', **self.owner(), pin=pin['pin'], offset=0, length=100)
        self.assertEqual(data, b'x' * 100)
        with self.assertRaisesRegex(B.CameraError, 'blocked'):
            self.allocate()

    def test_snapshot_heartbeat_keeps_pins_but_owner_logout_closes(self):
        row = self.fill()[0]
        pin, _ = self.request('pin.open', **self.owner(), capture_id=row['id'], asset='clip')
        self.broker.snapshot(snapshot(self.clock, 2))
        self.assertIn(pin['pin'], self.catalog.pins)
        value = snapshot(self.clock, 3); value['owners'] = {}
        self.broker.snapshot(value)
        self.assertFalse(self.catalog.pins)

    def test_revoke_denies_before_cleanup_and_does_not_need_auth(self):
        row = self.fill()[0]
        self.broker.authority.value = None
        self.request('revoke', installation=INSTALL)
        with self.assertRaises(B.CameraError):
            self.request('pin.open', **self.owner(), capture_id=row['id'], asset='clip')
        self.wait(lambda: not self.broker.cleanup)
        self.assertFalse(self.catalog.list(INSTALL))

    def test_expiry_closes_idle_pins_without_any_producer(self):
        row = self.fill()[0]
        self.catalog.pin_open(INSTALL, row['id'], OWNER)
        self.clock.advance(10)
        self.broker.tick()
        self.assertFalse(self.catalog.pins)

    def test_no_partial_cleanup_with_uncertain_cgroup(self):
        path = self.catalog.root / 'pending' / ('f' * 32 + '.mp4.part')
        path.write_bytes(b'partial')
        with self.assertRaisesRegex(S.StorageError, 'uncertain'):
            self.catalog.reconcile(False)
        self.assertTrue(path.exists())
        self.catalog.reconcile(True)
        self.assertFalse(path.exists())

    def test_free_reserve_refuses_before_worker_or_audit(self):
        self.catalog.free = lambda: S.FREE_RESERVE
        token = self.allocate('capture', 1)
        self.broker.start(token)
        self.wait(lambda: self.broker.live is None)
        self.assertFalse(self.workers)
        self.assertFalse(any(e['event'] == 'camera.intent' for e in self.audit.events))

    def test_pin_open_refuses_symlink(self):
        row = self.fill()[0]
        path = self.catalog.path(row); path.unlink(); path.symlink_to('/etc/passwd')
        with self.assertRaises(OSError):
            self.catalog.pin_open(INSTALL, row['id'], OWNER)


class CatalogStartupTests(unittest.TestCase):
    def test_bad_catalog_or_unsafe_child_closes_the_acquired_lock(self):
        if not Path('/proc/self/fd').is_dir():
            self.skipTest('needs proc fd inventory')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.chmod(0o700)
            catalog = root / 'catalog.json'
            catalog.write_text('{')
            catalog.chmod(0o600)
            before = len(os.listdir('/proc/self/fd'))
            for _ in range(3):
                with self.assertRaisesRegex(S.StorageError, 'camera_catalog_invalid'):
                    S.Catalog(root)
                self.assertEqual(len(os.listdir('/proc/self/fd')), before)
            catalog.unlink()
            (root / 'pending').chmod(0o755)
            with self.assertRaisesRegex(S.StorageError, 'camera_storage_unsafe'):
                S.Catalog(root)
            self.assertEqual(len(os.listdir('/proc/self/fd')), before)
            (root / 'pending').chmod(0o700)
            store = S.Catalog(root)
            store.close()
            self.assertEqual(len(os.listdir('/proc/self/fd')), before)


    def test_unsafe_storage_root_mode_is_refused_before_catalog_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.chmod(0o755)
            with self.assertRaisesRegex(S.StorageError, 'camera_storage_unsafe'):
                S.Catalog(root)
            self.assertFalse((root / '.lock').exists())
            self.assertFalse((root / 'catalog.json').exists())

    def test_catalog_key_must_match_the_row_installation_and_id(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); root.chmod(0o700)
            store = S.Catalog(root); store.close()
            row = {'installation': INSTALL, 'id': 'f' * 32, 'seq': 1, 'bytes': 1, 'poster_bytes': 0,
                   'clip_present': True, 'poster_present': False, 'tombstone': False, 'seconds': 1,
                   'shorter': False, 'digest': DIGEST, 'grant_revision': 1}
            path = root / 'catalog.json'
            path.write_text(json.dumps({'schema': 1, 'seq': 1, 'rows': {INSTALL + '.' + 'e' * 32: row}}))
            path.chmod(0o600)
            with self.assertRaisesRegex(S.StorageError, 'camera_catalog_invalid'):
                S.Catalog(root)

class WireTests(unittest.TestCase):
    def test_exact_roundtrip_with_real_socket(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close); self.addCleanup(b.close)
        data = b'x' * 65536
        sender = threading.Thread(target=lambda: W.send(a, {'ok': True}, data))
        sender.start()
        header, received = W.recv(b)
        sender.join(1)
        self.assertEqual(header, {'ok': True, 'payload_bytes': len(data)})
        self.assertEqual(received, data)

    def test_bad_length_short_payload_and_duplicate_header(self):
        frames = [struct.pack('!I', 4097), struct.pack('!I', 4) + b'{}',
                  struct.pack('!I', 37) + b'{"payload_bytes":0,"payload_bytes":0}']
        for frame in frames:
            a, b = socket.socketpair()
            try:
                a.sendall(frame); a.shutdown(socket.SHUT_WR)
                with self.assertRaises(W.ProtocolError):
                    W.recv(b)
            finally:
                a.close(); b.close()

    def test_slow_header_has_whole_frame_budget(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close); self.addCleanup(b.close)
        a.sendall(b'\0')
        start = time.monotonic()
        with self.assertRaises(W.ProtocolError):
            W.recv(b, budget=0.05)
        self.assertLess(time.monotonic() - start, 0.2)

    def test_incremental_decoder_and_hard_buffer_limit(self):
        d = W.Decoder(); raw = W.encode({'t': 'x'}, b'data')
        for byte in raw[:-1]:
            d.feed(bytes([byte])); self.assertIsNone(d.pop())
        d.feed(raw[-1:]); header, payload = d.pop()
        self.assertEqual(payload, b'data')
        with self.assertRaises(W.ProtocolError):
            d.feed(b'x' * (W.FRAME_MAX + 1))


class MuxTests(unittest.TestCase):
    def test_missing_encoder_frame_preserves_timeline(self):
        with tempfile.TemporaryDirectory() as root:
            r = M.Recorder(Path(root) / 'raw', Path(root) / 'final', 10000)
            try:
                r.set_codec(CODEC); r.sample(IDR, 0); r.sample(PFRAME, 133_333_333)
                r.finish()
                self.assertAlmostEqual(r.seconds, 0.2)
            finally:
                r.close()

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'host encoder/probe optional')
    def test_independent_ffprobe_accepts_real_baseline_capture_samples(self):
        def decode_hex(raw):
            return bytes.fromhex(''.join(line.split(':', 1)[1].split('  ', 1)[0].replace(' ', '')
                                         for line in raw.strip().splitlines()))
        with tempfile.TemporaryDirectory() as root:
            root = Path(root); source = root / 'source.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=black:size=540x960:rate=15',
                            '-frames:v', '3', '-c:v', 'libx264', '-preset', 'ultrafast', '-profile:v', 'baseline',
                            '-tune', 'zerolatency', '-pix_fmt', 'yuv420p', '-an', str(source)], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=20)
            data = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                              '-show_streams', '-show_packets', '-show_data', '-of', 'json', str(source)], timeout=10))
            r = M.Recorder(root / 'raw', root / 'capture.mp4', 100000)
            try:
                r.set_codec(decode_hex(data['streams'][0]['extradata']))
                for packet in data['packets']:
                    r.sample(decode_hex(packet['data']), int(decimal.Decimal(packet['pts_time']) * 10 ** 9))
                r.finish()
                result = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-show_format',
                                                             '-of', 'json', str(r.final_part)], timeout=10))
                video = result['streams'][0]
                self.assertEqual((video['width'], video['height'], video['nb_frames']), (540, 960, '3'))
                self.assertAlmostEqual(float(result['format']['duration']), 0.2, places=3)
            finally:
                r.close()
    def test_counting_writer_refuses_before_over_cap_write(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'part'
            writer = M.CountedFile(path, 3)
            try:
                writer.write(b'ab')
                with self.assertRaisesRegex(M.CaptureError, 'byte_cap'):
                    writer.write(b'cd')
            finally:
                writer.close()
            self.assertEqual(path.read_bytes(), b'ab')

    def test_faststart_and_final_metadata_are_in_counted_cap(self):
        with tempfile.TemporaryDirectory() as root:
            r = M.Recorder(Path(root) / 'raw', Path(root) / 'final', 10000)
            try:
                r.set_codec(CODEC); r.sample(IDR, 0); r.sample(PFRAME, 66_666_667)
                size = r.finish(); M.validate(r.final_part, size)
                raw = r.final_part.read_bytes()
                self.assertLess(raw.index(b'moov'), raw.index(b'mdat'))
            finally:
                r.close()


class QualificationTests(unittest.TestCase):
    def fixture(self, root):
        source, units = root / 'payload', root / 'units'
        source.mkdir(); units.mkdir()
        for name in Q.FILES:
            shutil.copyfile(SOURCE / name, source / name); (source / name).chmod(0o644)
        for name in Q.UNITS:
            shutil.copyfile(SOURCE / name, units / name); (units / name).chmod(0o644)
        import hashlib
        value = {'schema': 1, 'component': 'lumenos-camera-broker', 'source_commit': 'a' * 40,
                 'kernel_release': 'test-kernel', 'kernel_version': '#1 test', 'caps': Q.CAPS,
                 'files': {n: hashlib.sha256((source / n).read_bytes()).hexdigest() for n in Q.FILES},
                 'units': {n: hashlib.sha256((units / n).read_bytes()).hexdigest() for n in Q.UNITS},
                 'checks': {n: True for n in Q.CHECKS}, 'evidence_sha256': 'b' * 64}
        receipt = root / 'qualification.json'
        receipt.write_text(json.dumps(value)); receipt.chmod(0o600)
        return source, units, receipt, value

    def test_absent_marker_or_untyped_boolean_never_qualifies(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertFalse(Q.qualified(root / 'missing', SOURCE, SOURCE))
            source, units, receipt, value = self.fixture(root)
            receipt.write_text('true')
            self.assertFalse(Q.qualified(receipt, source, units, owner=os.geteuid(), kernel='test-kernel', kernel_version='#1 test', source_commit='a' * 40))

    def test_receipt_binds_payload_units_caps_kernel_and_all_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            source, units, receipt, value = self.fixture(Path(temp))
            verify = lambda: Q.qualified(receipt, source, units, owner=os.geteuid(), kernel='test-kernel', kernel_version='#1 test', source_commit='a' * 40)
            self.assertTrue(verify())
            value['checks']['source_format_isolation'] = False
            receipt.write_text(json.dumps(value)); self.assertFalse(verify())
            value['checks']['source_format_isolation'] = True
            receipt.write_text(json.dumps(value))
            (units / Q.UNITS[0]).write_text('different unit')
            self.assertFalse(verify())

    def test_unknown_dropin_refuses_qualification(self):
        with tempfile.TemporaryDirectory() as temp:
            source, units, receipt, value = self.fixture(Path(temp))
            (units / (Q.UNITS[0] + '.d')).mkdir()
            self.assertFalse(Q.qualified(receipt, source, units, owner=os.geteuid(), kernel='test-kernel', kernel_version='#1 test', source_commit='a' * 40))


    def test_runtime_vendor_and_type_wide_dropins_refuse_static_qualification(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, units, receipt, _ = self.fixture(root)
            for location in ('run/systemd/system', 'usr/lib/systemd/system'):
                folder = root / location; folder.mkdir(parents=True)
                for name in (Q.UNITS[0] + '.d', 'service.d', 'socket.d', 'lumenos-.service.d', 'lumenos-camera-.socket.d'):
                    override = folder / name
                    override.mkdir()
                    self.assertFalse(Q.qualified(receipt, source, units, owner=os.geteuid(), kernel='test-kernel',
                                                kernel_version='#1 test', source_commit='a' * 40,
                                                unit_roots=[folder]))
                    override.rmdir()
                self.assertTrue(Q.qualified(receipt, source, units, owner=os.geteuid(), kernel='test-kernel',
                                           kernel_version='#1 test', source_commit='a' * 40, unit_roots=[folder]))


if __name__ == '__main__':
    unittest.main()
