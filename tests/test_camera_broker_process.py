"""Real host child-process and socket-boundary tests; never starts a camera or unit."""
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'services/lumenos-camera-broker'
sys.path.insert(0, str(SOURCE))
import broker as B
import storage as S
import wire as W
sys.path.pop(0)


class ProcessTests(unittest.TestCase):
    def child(self, source):
        worker = B.ProcessWorker.__new__(B.ProcessWorker)
        worker.proc = subprocess.Popen([sys.executable, '-I', '-c', source], stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                        start_new_session=True, close_fds=True)
        worker.pid = worker.proc.pid
        os.set_blocking(worker.proc.stdout.fileno(), False)
        worker.decoder, worker.eof = W.Decoder(), False
        def cleanup():
            if worker.proc.returncode is None:
                try:
                    os.killpg(worker.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                worker.proc.wait(timeout=2)
            worker.proc.stdout.close()
        self.addCleanup(cleanup)
        return worker

    def test_exited_leader_is_not_reaped_until_close(self):
        worker = self.child('pass')
        end = time.monotonic() + 1
        while worker.poll() is None and time.monotonic() < end:
            time.sleep(0.002)
        self.assertEqual(worker.poll(), 0)
        info = os.waitid(os.P_PID, worker.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        self.assertEqual(info.si_pid, worker.pid, 'zombie holds pid/pgid identity through group cleanup')
        worker.events(); worker.close()
        self.assertEqual(worker.proc.returncode, 0)
        self.assertTrue(worker.proc.stdout.closed)

    def test_silent_partial_worker_has_one_frame_deadline(self):
        worker = self.child("import os,time;os.write(1,b'\\0\\0\\0\\100{}');time.sleep(60)")
        end = time.monotonic() + 1
        caught = False
        while time.monotonic() < end:
            try:
                worker.events()
            except W.ProtocolError:
                caught = True
                break
            time.sleep(0.01)
        self.assertTrue(caught, 'partial open pipe must expire, not block forever')

    def test_truncated_eof_is_typed_refusal(self):
        worker = self.child("import os;os.write(1,b'\\0\\0\\0\\100{}')")
        end = time.monotonic() + 1
        caught = False
        while time.monotonic() < end:
            try:
                worker.events()
            except B.CameraError as exc:
                caught = str(exc) == 'camera_worker_truncated'
                break
            time.sleep(0.002)
        self.assertTrue(caught)

    def test_expired_lease_escalates_and_reaps_ignoring_child(self):
        with tempfile.TemporaryDirectory() as temp:
            catalog = S.Catalog(Path(temp) / 'state', free=lambda: 1 << 30)
            self.addCleanup(catalog.close)
            catalog.reconcile(True)
            workers = []
            def spawn(_kind):
                worker = self.child("""import os,signal,time,json,struct
signal.signal(signal.SIGTERM,signal.SIG_IGN)
h=json.dumps({'t':'source','seq':1,'pts_ns':0,'monotonic_ns':time.monotonic_ns(),'payload_bytes':0}).encode()
os.write(1,struct.pack('!I',len(h))+h)
time.sleep(60)
""")
                workers.append(worker)
                return worker
            class Audit:
                failed = False
                def intent(self, _): pass
                def attempt(self, _): pass
            engine = B.Broker(catalog, '12345678-1234-1234-1234-123456789abc', qualified=True,
                              worker_factory=spawn, audit=Audit())
            self.addCleanup(engine.close)
            installation, owner = 'a' * 32, 'b' * 64
            engine.snapshot({'boot': engine.boot, 'control_generation': 'c' * 32, 'revision': 1,
                'expires_ns': time.monotonic_ns() + 5_000_000_000, 'privacy_gen': 1, 'camera_allowed': True,
                'owners': {owner: 'epoch'}, 'grants': {installation: {'digest': 'd' * 64, 'revision': 1,
                'capabilities': ['camera:preview'], 'exceptions': ['camera-without-indicator'], 'limits': {}}}})
            engine.prepare('e' * 32, 'preview', installation, owner, 'epoch')
            session = engine.open('e' * 32, 0.5)['session']
            engine.start(session)
            started = time.monotonic()
            while engine.live is not None and time.monotonic() - started < 4:
                engine.tick(); time.sleep(0.005)
            self.assertIsNone(engine.live)
            self.assertEqual(workers[0].proc.returncode, -signal.SIGKILL)
            self.assertTrue(workers[0].proc.stdout.closed)
            self.assertGreaterEqual(time.monotonic() - started, 2.4)
            self.assertLess(time.monotonic() - started, 4)

    def test_default_disabled_units_have_the_required_boundary(self):
        service = (SOURCE / 'lumenos-camera-broker.service').read_text()
        listener = (SOURCE / 'lumenos-camera-broker.socket').read_text()
        for line in ('DynamicUser=yes', 'User=lumenos-camera', 'PrivateNetwork=yes', 'IPAddressDeny=any',
                     'DevicePolicy=closed', 'DeviceAllow=/dev/video10 rw', 'CapabilityBoundingSet=',
                     'PrivateUsers=no', 'NoNewPrivileges=yes', 'ProtectSystem=strict', 'StateDirectoryMode=0700',
                     'KillMode=control-group', 'Restart=no', 'RestrictAddressFamilies=AF_UNIX',
                     'SupplementaryGroups=video'):
            self.assertIn(line + '\n', service)
        self.assertEqual(service.count('DeviceAllow='), 1)
        self.assertNotIn('[Install]', '\n'.join(l for l in service.splitlines() if not l.startswith('#')))
        self.assertIn('ListenStream=/run/lumenos-camera-broker\n', listener)
        self.assertIn('SocketUser=root\n', listener)
        self.assertIn('SocketMode=0600\n', listener)


if __name__ == '__main__':
    unittest.main()
