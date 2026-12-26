"""Regressions for code-lulu's review of 6ef434d
(/fast-pool/projects/mirror-notes/code-lulu-reviews/wakeword-6ef434d/REVIEW.md).
Private fixtures, injected captures, a fake indicator adapter and loopback fake HTTP only:
no microphone, no privilege, no Mirror."""
import json
import os
import socket
import stat
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from wakeword_support import HAVE_NUMPY, HAVE_RUNTIME, REPO, SERVICE, WAKEWORD_ROOT, WAKEWORD_RUNTIME, load_tool

if HAVE_NUMPY:
    import numpy as np
    from lumenos_wakeword import config as C
    from lumenos_wakeword import indicator as I
    from lumenos_wakeword import net as N
    from lumenos_wakeword.audio import ArrayCapture
    from lumenos_wakeword.daemon import CollectRefused, WakeWordService
    from lumenos_wakeword.spool import Spool, SpoolError


def tone(seconds, freq=440.0, amp=8000):
    t = np.arange(int(seconds * 16000)) / 16000
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16)


class FakeAdapter:
    """In-test stand-in for control's UID-scoped local indicator adapter (INDICATOR-PROTOCOL.md)."""

    def __init__(self, folder, grant=True):
        self.path = str(Path(folder) / 'wakeword.sock')
        self.grant = grant
        self.requests = []
        self.leases = {}
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        self.sock.listen(8)
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                line = conn.makefile('rb').readline(4096)
                req = json.loads(line)
                self.requests.append(req)
                op = req.get('op')
                if op == 'lease' and self.grant:
                    lid = 'L%d' % len(self.requests)
                    self.leases[lid] = req['kind']
                    reply = {'ok': True, 'lease_id': lid, 'ttl_s': req['ttl_s']}
                elif op == 'renew' and self.grant and req.get('lease_id') in self.leases:
                    reply = {'ok': True, 'lease_id': req['lease_id'], 'ttl_s': req['ttl_s']}
                elif op == 'release':
                    self.leases.pop(req.get('lease_id'), None)
                    reply = {'ok': True}
                elif op == 'toast':
                    reply = {'ok': True}
                else:
                    reply = {'ok': False, 'error': 'indicator_unavailable'}
                conn.sendall(json.dumps(reply).encode() + b'\n')

    def close(self):
        self.sock.close()


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class IndicatorTests(unittest.TestCase):
    def test_missing_adapter_refuses_lease(self):
        client = I.IndicatorClient('/nonexistent/wakeword.sock', peer_uid=os.getuid())
        with self.assertRaises(I.IndicatorUnavailable):
            client.lease('mic-recording', 30)

    def test_lease_renew_release_and_protocol_lines(self):
        with tempfile.TemporaryDirectory() as d:
            adapter = FakeAdapter(d)
            try:
                client = I.IndicatorClient(adapter.path, peer_uid=os.getuid())
                lease = I.Lease(client, 'mic-recording', ttl_s=6, renew_every_s=0.2)
                lease.acquire()
                self.assertTrue(lease.valid())
                time.sleep(0.5)
                self.assertGreaterEqual(sum(r['op'] == 'renew' for r in adapter.requests), 1)
                lease.release()
                self.assertFalse(lease.valid())
                self.assertEqual(adapter.requests[0], {'schema': 1, 'op': 'lease', 'kind': 'mic-recording', 'ttl_s': 6})
                self.assertEqual(adapter.requests[-1]['op'], 'release')
            finally:
                adapter.close()

    def test_wrong_peer_uid_refused(self):
        with tempfile.TemporaryDirectory() as d:
            adapter = FakeAdapter(d)
            try:
                client = I.IndicatorClient(adapter.path, peer_uid=os.getuid() + 1)
                with self.assertRaises(I.IndicatorUnavailable):
                    client.lease('mic-recording', 30)
            finally:
                adapter.close()

    def test_lost_lease_goes_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            adapter = FakeAdapter(d)
            try:
                lease = I.Lease(I.IndicatorClient(adapter.path, peer_uid=os.getuid()), 'mic-recording',
                                ttl_s=1, renew_every_s=0.1)
                lease.acquire()
                adapter.grant = False                   # adapter stops honouring the lease
                deadline = time.monotonic() + 3
                while lease.valid() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertFalse(lease.valid())
                lease.release()
            finally:
                adapter.close()


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class CollectFailsClosedTests(unittest.TestCase):
    def cfg(self, folder, **notify):
        return C.validate({'request': {'vad': 'energy'},
                           'collect': {'enabled': True, 'spool': str(Path(folder) / 'spool')},
                           'notify': notify or {'backend': 'log'},
                           'indicator': {'socket': str(Path(folder) / 'wakeword.sock')}})

    def test_collect_refused_without_adapter_even_with_log_or_https_toasts(self):
        with tempfile.TemporaryDirectory() as d:
            for notify in ({'backend': 'log'}, {'backend': 'https-transitional', 'url': 'https://192.168.1.196:8443'}):
                with self.subTest(notify=notify['backend']), self.assertRaises(CollectRefused):
                    WakeWordService.start_collect(self.cfg(d, **notify), peer_uid=os.getuid())
            self.assertFalse((Path(d) / 'spool').exists())

    def test_collect_stops_capture_when_lease_lost(self):
        from lumenos_wakeword.engine import FRAME
        with tempfile.TemporaryDirectory() as d:
            adapter = FakeAdapter(d)
            try:
                cfg = self.cfg(d)
                spool, lease = WakeWordService.start_collect(cfg, peer_uid=os.getuid())
                self.assertEqual(adapter.requests[0]['kind'], 'mic-recording')
                lease.release()                     # swap in a short lease so loss is quick to see
                lease = I.Lease(I.IndicatorClient(adapter.path, peer_uid=os.getuid()), 'mic-recording',
                                ttl_s=1, renew_every_s=0.1).acquire()

                class Engine:
                    n = 0
                    def process(self, f):
                        self.n += 1
                        return 0.9 if self.n in (26, 120) else 0.0
                    def reset(self):
                        pass
                service = WakeWordService(cfg, Engine(), N.LogNotifier(), N.BridgeClient(cfg['bridge']),
                                          spool=spool, lease=lease, threaded=False)
                quiet = np.zeros(16000 * 2, dtype=np.int16)
                part1 = np.concatenate((quiet, tone(0.6), quiet, quiet))
                service.run_frames(ArrayCapture(part1).frames())
                self.assertEqual(len(spool.listing()['unreviewed']), 1)
                adapter.grant = False
                time.sleep(1.5)
                self.assertFalse(lease.valid())
                # 8bfca31 review: losing the collection lease stops capture, not only saving
                with self.assertRaises(I.IndicatorUnavailable):
                    service.run_frames(ArrayCapture(np.concatenate((quiet, quiet, tone(0.6), quiet, quiet))).frames())
                self.assertEqual(len(spool.listing()['unreviewed']), 1)          # no clip without a lease
                lease.release()
            finally:
                adapter.close()


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class DataToolOrderTests(unittest.TestCase):
    """repro-consent-order.py: nothing may open the mic before consent/args/indicator."""

    def setUp(self):
        self.tool = load_tool('wakeword_data_review', SERVICE / 'lumenos-wakeword-data')
        self.cfg = C.validate({'indicator': {'socket': '/nonexistent/wakeword.sock'}})

    def run_tool(self, argv):
        with mock.patch.object(self.tool.config_mod, 'load', return_value=self.cfg), \
             mock.patch.object(self.tool.os, 'geteuid', return_value=0), \
             mock.patch.object(self.tool, 'Spool'), \
             mock.patch.object(self.tool, 'ProcessCapture') as capture, \
             mock.patch('sys.stderr'):
            capture.return_value.frames.return_value = iter(())
            code = self.tool.main(['--config', '/synthetic/not-read'] + argv)
        return code, capture.call_count

    def test_background_without_consent_never_opens_capture(self):
        self.assertEqual(self.run_tool(['background', '--minutes', '1']), (2, 0))

    def test_invalid_record_args_never_open_capture(self):
        for argv in (['record', '--count', '0', '--speaker', 'x'], ['record', '--count', '3', '--speaker', 'Bad Name'],
                     ['background', '--minutes', '999', '--i-have-household-consent']):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_tool(argv), (2, 0))

    def test_no_indicator_adapter_never_opens_capture(self):
        code, calls = self.run_tool(['record', '--count', '2', '--speaker', 'riley'])
        self.assertEqual((code, calls), (3, 0))
        code, calls = self.run_tool(['background', '--minutes', '1', '--i-have-household-consent'])
        self.assertEqual((code, calls), (3, 0))


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class SpoolSymlinkTests(unittest.TestCase):
    """repro-spool.py and friends: root tools must never act outside the spool."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.outside = self.base / 'outside-prefix'
        self.outside.mkdir()
        self.record = self.outside / '20261222T100000Z-x.wav'
        self.record.write_bytes(b'synthetic, not audio')

    def tearDown(self):
        self.tmp.cleanup()

    def spool(self, root):
        return Spool(root, 10, 1 << 20, trusted_root=self.base)

    def test_category_symlink_purge_refused(self):
        root = self.base / 'spool'
        root.mkdir(mode=0o700)
        (root / 'background').symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(SpoolError):
            self.spool(root).purge('background')
        self.assertTrue(self.record.exists())

    def test_root_spool_symlink_refused(self):
        (self.base / 'spool').symlink_to(self.outside, target_is_directory=True)
        s = self.spool(self.base / 'spool')
        for call in (s.ensure, s.listing, lambda: s.purge('positive'), lambda: s.save('positive', tone(0.1), 'x')):
            with self.assertRaises(SpoolError):
                call()
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), [self.record.name])

    def test_symlinked_or_fifo_clip_refused(self):
        s = self.spool(self.base / 'spool')
        s.ensure()
        unrev = self.base / 'spool/unreviewed'
        (unrev / '20261222T100001Z-link.wav').symlink_to(self.record)
        os.mkfifo(unrev / '20261222T100002Z-fifo.wav')
        for name in ('20261222T100001Z-link.wav', '20261222T100002Z-fifo.wav'):
            with self.subTest(name=name), self.assertRaises(SpoolError):
                s.label(name, 'positive')
        (self.base / 'spool/positive/20261222T100003Z-l2.wav').symlink_to(self.record)
        with self.assertRaises(SpoolError):
            s.purge('positive')
        self.assertTrue(self.record.exists())
        self.assertEqual(s.listing()['unreviewed'], [])          # specials are not listed as clips

    def test_category_replaced_by_symlink_after_ensure(self):
        s = self.spool(self.base / 'spool')
        s.ensure()
        cat = self.base / 'spool/positive'
        cat.rmdir()
        cat.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(SpoolError):
            s.save('positive', tone(0.1), 'x')
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), [self.record.name])

    def test_normal_operations_still_work_and_modes(self):
        s = self.spool(self.base / 'spool')
        s.ensure()
        clip = s.save('unreviewed', tone(0.2), 'trigger-600')
        self.assertEqual(stat.S_IMODE(os.lstat(clip).st_mode), 0o600)
        self.assertEqual(s.label(clip.name, 'false_triggers').parent.name, 'false_triggers')
        self.assertEqual(s.purge('false_triggers'), 1)


@unittest.skipUnless(HAVE_NUMPY, 'numpy required')
class TotalDeadlineTests(unittest.TestCase):
    """repro-deadline.py: one total deadline across connect, send, headers and body."""

    def serve(self, handler):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        return 'http://127.0.0.1:%d/test' % server.server_port

    def check(self, handler, limit=0.1):
        url = self.serve(handler)
        start = time.monotonic()
        with self.assertRaises(N.NetError):
            N.post(url, b'synthetic', {}, connect_timeout=limit, timeout=limit)
        self.assertLess(time.monotonic() - start, limit + 0.06)

    def test_slow_body_drip(self):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', '0')))
                self.send_response(200); self.send_header('Content-Length', '8'); self.end_headers()
                try:
                    for _ in range(8):
                        self.wfile.write(b'x'); self.wfile.flush(); time.sleep(.04)
                except OSError:
                    pass
        self.check(H)

    def test_slow_header_drip(self):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', '0')))
                try:
                    for byte in b'HTTP/1.1 200 OK\r\nX-Slow: ' + b'y' * 10:
                        self.wfile.write(bytes([byte])); self.wfile.flush(); time.sleep(.03)
                except OSError:
                    pass
        self.check(H)

    def test_no_eof_after_headers(self):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', '0')))
                self.send_response(200); self.end_headers(); self.wfile.flush(); time.sleep(1)
        self.check(H)

    def test_ok_response_still_parsed(self):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', '0')))
                self.send_response(202); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}')
        status, body = N.post(self.serve(H), b'synthetic', {}, connect_timeout=1, timeout=2)
        self.assertEqual((status, body), (202, b'{}'))

    def test_stale_queued_request_discarded(self):
        cfg = C.validate({'bridge': {'url': 'https://192.168.1.10/u'}})
        calls = []
        bridge = N.BridgeClient(cfg['bridge'], poster=lambda *a, **k: calls.append(1) or (202, b''))
        service = WakeWordService(cfg, object(), N.LogNotifier(), bridge, threaded=False)
        from lumenos_wakeword.audio import wav_bytes
        service._deliver(wav_bytes(tone(0.2)), 'a' * 16, 0.9, queued_at=time.monotonic() - 60)
        self.assertEqual(calls, [])
        self.assertIn(('bridge', 'stale'), service.events)


class UnitAndStagingTests(unittest.TestCase):
    def test_limit_core(self):
        text = (SERVICE / 'lumenos-wakeword.service').read_text()
        self.assertIn('\nLimitCORE=0\n', text)
        self.assertIn('#MemoryDenyWriteExecute=yes', text)

    def test_registry_names_match_control_mapping(self):
        # control 2d0e998: 'wakeword-marker' -> 'enable-wakeword', ('lumenos-wakeword.service', ..., ['microphone','network'])
        row = json.loads((REPO / 'services/lumenos-control/server/services/wakeword.json').read_text())
        self.assertEqual((row['id'], row['unit'], row['requires'], row['uses']),
                         ('wakeword', 'lumenos-wakeword.service', ['wakeword-marker'], ['microphone', 'network']))

    def test_required_runtime_packages_listed(self):
        names = [l.split()[0] for l in (REPO / 'image/required-wakeword-packages.txt').read_text().splitlines()
                 if l.strip() and not l.startswith('#')]
        self.assertEqual(names, ['python3-numpy'])  # onnxruntime: locked wheel, not Debian's (SIGILL on the A53)

    def staging(self):
        prep = load_tool('prepare_wakeword_review', REPO / 'image/prepare-wakeword.py')
        lock = json.loads((SERVICE / 'models.lock.json').read_text())
        if not (WAKEWORD_ROOT / lock['wakeword_models']['hey_lumen']['onnx']['source']).is_file():
            self.skipTest('model sources not found')
        if not HAVE_RUNTIME:
            self.skipTest('runtime wheel not found')
        return prep

    def test_staging_preflights_before_writing(self):
        prep = self.staging()
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as root:
            # A tampered model must leave the root completely untouched.
            lock = json.loads((SERVICE / 'models.lock.json').read_text())
            for entry in prep.model_plan(lock, ('onnx',)).values():
                target = Path(src) / entry['source']
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((WAKEWORD_ROOT / entry['source']).read_bytes())
            victim = Path(src) / lock['wakeword_models']['hey_lumen2']['onnx']['source']
            victim.write_bytes(victim.read_bytes()[:-1] + b'\0')
            with self.assertRaises(prep.PrepareError):
                prep.install(root, src, ('onnx',), WAKEWORD_RUNTIME)
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_staging_refuses_dangling_activation_symlink_and_overwrite(self):
        prep = self.staging()
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'etc/lumenos').mkdir(parents=True)
            (Path(root) / 'etc/lumenos/wakeword.json').symlink_to('/nonexistent-target')
            with self.assertRaises(prep.PrepareError):
                prep.install(root, WAKEWORD_ROOT, ('onnx',), WAKEWORD_RUNTIME)
            self.assertFalse((Path(root) / 'opt').exists())
        with tempfile.TemporaryDirectory() as root:
            prep.install(root, WAKEWORD_ROOT, ('onnx',), WAKEWORD_RUNTIME)
            with self.assertRaises(prep.PrepareError):
                prep.install(root, WAKEWORD_ROOT, ('onnx',), WAKEWORD_RUNTIME)       # never overwrites a staged tree


if __name__ == '__main__':
    unittest.main()
