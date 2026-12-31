"""Owner camera live-view helper: peer, privacy and device checks, one JSON line, then the child's
bytes untouched; hang-up, privacy block and child exit all end it. A fake child stands in for ffmpeg;
no camera, no systemd, nothing written."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


H = load('camera_view_helper_under_test', BASE / 'camera-view-helper.py')
REAL_CONTROL_UID = H.control_uid

# Prints mpjpeg-like parts (binary payload with every byte value), then idles or exits.
FAKE = r'''
import os, sys, time
frames, then = int(sys.argv[1]), sys.argv[2]
payload = bytes(range(256)) * 4
for i in range(frames):
    part = b'--lumenosview\r\nContent-type: image/jpeg\r\nContent-length: %d\r\n\r\n' % len(payload) + payload + b'\r\n'
    os.write(1, part)
if then == 'idle':
    time.sleep(60)
elif then == 'stubborn':
    import signal
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    os.write(1, b'ready')
    time.sleep(60)
'''
PAYLOAD = bytes(range(256)) * 4
PART = b'--lumenosview\r\nContent-type: image/jpeg\r\nContent-length: %d\r\n\r\n' % len(PAYLOAD) + PAYLOAD + b'\r\n'


def unit(name):
    rows = {}
    for row in (BASE / name).read_text().splitlines():
        if '=' in row and not row.startswith('#'):
            key, value = row.split('=', 1)
            rows.setdefault(key, []).append(value)
    return rows


class Helper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.fake = self.dir / 'fake-ffmpeg.py'
        self.fake.write_text(FAKE)
        self.work = self.dir / 'work'
        self.work.mkdir()
        self.allowed = True
        self.spawned = []
        real = H.subprocess.Popen

        def popen(*args, **kwargs):
            child = real(*args, cwd=self.work, **kwargs)
            self.spawned.append(child)
            return child
        for patch in (mock.patch.object(H, 'control_uid', lambda: os.getuid()),
                      mock.patch.object(H, 'camera_allowed', lambda: self.allowed),
                      mock.patch.object(H, 'DEVICE', '/dev/null'),
                      mock.patch.object(H.subprocess, 'Popen', popen)):
            patch.start()
            self.addCleanup(patch.stop)
        self.child(3, 'idle')

    def child(self, frames, then):
        patch = mock.patch.object(H, 'ARGV', [sys.executable, '-I', str(self.fake), str(frames), then])
        patch.start()
        self.addCleanup(patch.stop)

    def start(self):
        """Run main() on one end of a socketpair as systemd would hand it over; return the peer."""
        peer, ours = socket.socketpair()
        self.addCleanup(peer.close)
        self.result = []
        self.thread = threading.Thread(target=lambda fd: self.result.append(H.main(fd)), args=(ours.detach(),), daemon=True)
        self.thread.start()
        peer.settimeout(5)
        return peer

    def finish(self, within):
        began = time.monotonic()
        self.thread.join(within)
        self.assertFalse(self.thread.is_alive(), 'helper still running after %.1f s' % within)
        for child in self.spawned:
            self.assertIsNotNone(child.returncode, 'child left running')
        return time.monotonic() - began

    def read_line(self, peer):
        raw = b''
        while not raw.endswith(b'\n'):
            chunk = peer.recv(1)
            self.assertTrue(chunk, 'closed before a full line')
            raw += chunk
        return raw

    def read_exact(self, peer, count):
        raw = b''
        while len(raw) < count:
            chunk = peer.recv(count - len(raw))
            if not chunk:
                break
            raw += chunk
        return raw

    def refused(self, error):
        peer = self.start()
        self.assertEqual(self.read_line(peer), ('{"ok":false,"error":"%s"}\n' % error).encode())
        self.assertEqual(peer.recv(1), b'')  # closed, nothing after the line
        self.finish(2)
        self.assertEqual(self.result, [error])
        self.assertEqual(self.spawned, [])

    def test_wrong_peer_uid_is_refused_before_anything_else(self):
        self.allowed = False  # forbidden wins: a stranger learns nothing about privacy or the camera
        with mock.patch.object(H, 'control_uid', lambda: os.getuid() + 1):
            self.refused('forbidden')

    def test_unknown_control_account_is_refused(self):
        with mock.patch.object(H, 'PEER_USER', 'lumenos-no-such-account-for-test'), mock.patch.object(H, 'control_uid', REAL_CONTROL_UID):
            self.refused('forbidden')

    def test_privacy_blocked_gives_the_error_line_and_no_child(self):
        self.allowed = False
        self.refused('privacy_camera_blocked')

    def test_missing_device_is_camera_unavailable(self):
        with mock.patch.object(H, 'DEVICE', str(self.dir / 'video10')):
            self.refused('camera_unavailable')

    def test_a_regular_file_in_place_of_the_device_is_camera_unavailable(self):
        (self.dir / 'video10').write_bytes(b'')
        with mock.patch.object(H, 'DEVICE', str(self.dir / 'video10')):
            self.refused('camera_unavailable')

    def test_missing_ffmpeg_is_camera_unavailable(self):
        with mock.patch.object(H, 'ARGV', [str(self.dir / 'no-ffmpeg')]):
            self.refused('camera_unavailable')

    def test_ok_line_then_the_childs_bytes_unmodified(self):
        peer = self.start()
        self.assertEqual(self.read_line(peer), b'{"ok":true}\n')
        self.assertEqual(self.read_exact(peer, 3 * len(PART)), PART * 3)
        peer.close()
        self.finish(2.5)
        self.assertEqual(self.result, ['peer_gone'])

    def test_peer_hang_up_kills_the_child_within_about_a_second_and_a_half(self):
        peer = self.start()
        self.read_line(peer)
        self.read_exact(peer, 3 * len(PART))
        self.assertIsNone(self.spawned[0].poll())
        peer.close()
        self.assertLess(self.finish(1.5), 1.5)
        self.assertEqual(self.result, ['peer_gone'])

    def test_peer_half_close_also_ends_it(self):
        peer = self.start()
        self.read_line(peer)
        peer.shutdown(socket.SHUT_WR)
        self.finish(1.5)
        self.assertEqual(self.result, ['peer_gone'])

    def test_a_child_that_ignores_sigterm_is_killed_after_the_grace(self):
        self.child(0, 'stubborn')
        peer = self.start()
        self.read_line(peer)
        self.assertEqual(self.read_exact(peer, 5), b'ready')  # its SIGTERM handler is installed
        peer.close()
        self.finish(2.5)
        self.assertEqual(self.spawned[0].returncode, -9)

    def test_privacy_block_mid_stream_kills_the_child_and_ends(self):
        peer = self.start()
        self.read_line(peer)
        self.read_exact(peer, 3 * len(PART))
        self.allowed = False
        self.finish(1.5)
        self.assertEqual(self.result, ['privacy_camera_blocked'])
        self.assertEqual(peer.recv(64), b'')  # stream just closes: no second line, no error text

    def test_child_exit_ends_the_helper(self):
        self.child(2, 'exit')
        peer = self.start()
        self.assertEqual(self.read_line(peer), b'{"ok":true}\n')
        self.assertEqual(self.read_exact(peer, 10 * len(PART)), PART * 2)  # then EOF
        self.finish(1.5)
        self.assertEqual(self.result, ['child_exit'])

    def test_the_peers_bytes_are_never_read_and_do_not_end_or_spin_it(self):
        peer = self.start()
        self.read_line(peer)
        peer.sendall(b'{"op":"anything"}\n' * 50)
        self.read_exact(peer, 3 * len(PART))
        time.sleep(0.7)
        self.assertTrue(self.thread.is_alive())
        peer.close()
        self.finish(1.5)

    def test_own_time_bound_ends_a_view(self):
        with mock.patch.object(H, 'MAX_S', 0.2):
            peer = self.start()
            self.read_line(peer)
            self.finish(2.5)
        self.assertEqual(self.result, ['max_time'])

    def test_connection_stays_blocking_for_the_child(self):
        peer, ours = socket.socketpair()
        self.addCleanup(peer.close)
        self.addCleanup(ours.close)
        self.assertEqual(H.peer_uid(ours.fileno()), os.getuid())
        self.assertFalse(fcntl.fcntl(ours.fileno(), fcntl.F_GETFL) & os.O_NONBLOCK)
        ours.getpeername()  # still open after the borrowed socket object is gone

    def test_nothing_is_written_to_disk(self):
        opened = []
        real_open = os.open

        def spy(path, flags, *args, **kwargs):
            opened.append((path, flags))
            return real_open(path, flags, *args, **kwargs)
        before = sorted(p.name for p in self.dir.rglob('*'))
        with mock.patch.object(os, 'open', spy), mock.patch('builtins.open', side_effect=AssertionError('helper opened a file')):
            peer = self.start()
            self.read_line(peer)
            self.read_exact(peer, 3 * len(PART))
            peer.close()
            self.finish(2.5)
        self.assertEqual(sorted(p.name for p in self.dir.rglob('*')), before)
        self.assertEqual(list(self.work.iterdir()), [])  # the child's working directory stays empty
        for path, flags in opened:
            self.assertFalse(flags & (os.O_CREAT | os.O_TRUNC | os.O_APPEND), path)
            self.assertTrue(flags & os.O_ACCMODE == os.O_RDONLY or path == os.devnull, path)
        source = (BASE / 'camera-view-helper.py').read_text()
        for word in ('open(', 'write_text', 'write_bytes', 'mkdir', 'rename', 'unlink', 'tempfile', 'shell=True', 'systemctl', 'camhub.service'):
            self.assertNotIn(word, source.replace('Popen(', ''))


class Command(unittest.TestCase):
    def test_argv_is_the_contracts_fixed_command(self):
        self.assertEqual(H.ARGV, ['/usr/bin/ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-f', 'v4l2', '-i', '/dev/video10',
                                  '-vf', 'fps=5,scale=960:540:flags=fast_bilinear,transpose=1,format=yuvj420p',
                                  '-c:v', 'mjpeg', '-q:v', '7', '-f', 'mpjpeg', '-boundary_tag', 'lumenosview', 'pipe:1'])
        self.assertEqual((H.DEVICE, H.FFMPEG, H.PEER_USER, H.POLL_S, H.GRACE_S), ('/dev/video10', '/usr/bin/ffmpeg', 'lumenos-control', 0.5, 1.0))
        self.assertNotIn('-an', H.ARGV)  # v4l2 input has no audio stream to drop
        self.assertFalse(any(a.startswith(('/tmp', '/var', '/run', 'file:', 'http', 'udp', 'tcp', 'rtp')) for a in H.ARGV))

    def test_real_privacy_gate_is_the_camera_sensor(self):
        with mock.patch.object(H.S, 'PrivacyPolicy') as policy:
            policy.return_value.allowed.return_value = False
            self.assertFalse(H.camera_allowed())
            policy.assert_called_once_with()
            policy.return_value.allowed.assert_called_once_with('camera')


class Units(unittest.TestCase):
    def test_socket_is_the_contracts(self):
        s = unit('lumenos-control-camera.socket')
        self.assertEqual({k: s[k] for k in ('ListenStream', 'SocketUser', 'SocketGroup', 'SocketMode', 'Accept', 'MaxConnections', 'WantedBy')},
                         {'ListenStream': ['/run/lumenos-control-camera.sock'], 'SocketUser': ['root'], 'SocketGroup': ['lumenos-control'],
                          'SocketMode': ['0660'], 'Accept': ['yes'], 'MaxConnections': ['1'], 'WantedBy': ['sockets.target']})

    def test_service_reaches_one_device_no_network_and_no_writable_path(self):
        u = unit('lumenos-control-camera@.service')
        self.assertEqual(u['DeviceAllow'], ['/dev/video10 rw'])
        self.assertEqual(u['DevicePolicy'], ['closed'])
        self.assertEqual(u['ExecStart'], ['/usr/bin/python3 -I -B /usr/local/lib/lumenos-control/camera-view-helper.py'])
        for key, value in {'PrivateNetwork': 'yes', 'IPAddressDeny': 'any', 'RestrictAddressFamilies': 'AF_UNIX', 'ProtectSystem': 'strict',
                           'ReadOnlyPaths': '/dev', 'ProtectHome': 'yes', 'NoNewPrivileges': 'yes', 'CapabilityBoundingSet': '', 'AmbientCapabilities': '',
                           'SupplementaryGroups': 'video', 'StandardInput': 'socket', 'StandardOutput': 'socket', 'StandardError': 'journal',
                           'RuntimeMaxSec': '660', 'KillMode': 'control-group', 'CPUQuota': '90%', 'MemoryMax': '192M',
                           'MemoryDenyWriteExecute': 'yes', 'SystemCallFilter': '@system-service', 'RestrictNamespaces': 'yes', 'LockPersonality': 'yes'}.items():
            self.assertEqual(u.get(key), [value], key)
        for key in ('StateDirectory', 'RuntimeDirectory', 'CacheDirectory', 'LogsDirectory', 'ConfigurationDirectory', 'ReadWritePaths',
                    'PrivateTmp', 'BindPaths', 'TemporaryFileSystem', 'Restart', 'ExecStartPre', 'ExecStartPost', 'ExecStopPost', 'Environment'):
            self.assertNotIn(key, u, key)
        self.assertNotIn('WantedBy', u)  # only the socket activates it

    def test_control_orders_after_the_socket_without_depending_on_it(self):
        u = unit('lumenos-control.service')
        self.assertIn('lumenos-control-camera.socket', u['Wants'][0].split())
        self.assertIn('lumenos-control-camera.socket', u['After'][0].split())
        self.assertNotIn('lumenos-control-camera.socket', u['Requires'][0].split())  # no camera must not stop owner settings

    def test_staged_like_the_privacy_helper(self):
        stage = load('camera_view_stage', BASE / 'stage-control.py')
        image = load('camera_view_image', ROOT / 'image/prepare-control.py')
        self.assertIn('camera-view-helper.py', stage.FILES)
        self.assertIn('lumenos-control-camera.socket', stage.UNITS)
        self.assertIn('lumenos-control-camera@.service', stage.UNITS)
        self.assertEqual(image.LINKS['etc/systemd/system/sockets.target.wants/lumenos-control-camera.socket'], '../lumenos-control-camera.socket')


if __name__ == '__main__':
    unittest.main()
