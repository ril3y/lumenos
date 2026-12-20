import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import re
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('gc520_session', str(REPO / 'rootfs/overlay/usr/local/sbin/lumenos-gc520-session'))
spec = importlib.util.spec_from_loader(loader.name, loader)
S = importlib.util.module_from_spec(spec); loader.exec_module(S)


class Session(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.proc = self.root / 'proc'
        (self.proc / '4242').mkdir(parents=True)
        # comm with spaces and a ')' must not confuse field 22 (start ticks)
        fields = ['S'] + ['0'] * 18 + ['987654']
        (self.proc / '4242/stat').write_text('4242 (weston (x) y) ' + ' '.join(fields) + ' 0 0\n')
        self.weston = self.root / 'weston'; self.weston.write_text('')
        (self.proc / '4242/exe').symlink_to(self.weston)
        (self.proc / '4242/status').write_text('Name:\tweston\nPPid:\t362\nUid:\t1000\t1000\t1000\t1000\n')
        (self.proc / '362').mkdir()
        (self.proc / '362/cgroup').write_text('0::/user.slice/user-1000.slice/session-1.scope\n')
        (self.proc / '4242/cgroup').write_text('0::/system.slice/lumenos-compositor.service\n')
        import socket as so
        self.sock = self.root / 'wayland-lumenos'
        s = so.socket(so.AF_UNIX); s.bind(str(self.sock)); s.close()
        self.boot = self.root / 'boot_id'; self.boot.write_text('B\n')
        self.status = self.root / 'status.json'
        self.record = {'state': 'ready', 'boot_id': 'B', 'uid': 1000, 'pid': 4242, 'starttime': '987654'}
        self.status.write_text(json.dumps(self.record))
        self.receipt = self.root / 'run/lumenos/gc520/session'

    def write(self, main_pid=0):
        return S.write(self.receipt, status=self.status, proc=self.proc, weston=self.weston, boot_id=self.boot,
                       socket_path=self.sock, main_pid=main_pid)

    def test_accepts_only_the_units_own_pam_session_scope(self):
        # PAMName=login: pam_systemd moves MainPID 362 and its Weston into session-1.scope.
        scope = '0::/user.slice/user-1000.slice/session-1.scope\n'
        (self.proc / '4242/cgroup').write_text(scope)
        self.assertTrue(S.in_unit_cgroup(4242, self.proc, 362))
        self.assertFalse(S.in_unit_cgroup(4242, self.proc, 0), 'no unit MainPID')
        self.assertFalse(S.in_unit_cgroup(4242, self.proc, 999), 'Weston parent is not the unit MainPID')
        (self.proc / '362/cgroup').write_text('0::/user.slice/user-1000.slice/session-3.scope\n')
        self.assertFalse(S.in_unit_cgroup(4242, self.proc, 362), 'leader in another session')
        for other in ('0::/user.slice/user-0.slice/session-1.scope\n', '0::/user.slice/user-1000.slice/user@1000.service\n'):
            (self.proc / '4242/cgroup').write_text(other); (self.proc / '362/cgroup').write_text(other)
            self.assertFalse(S.in_unit_cgroup(4242, self.proc, 362), other)

    def test_writes_exact_policy_format_durably(self):
        self.assertEqual(self.write(), (4242, 987654))
        text = self.receipt.read_text()
        self.assertEqual(text, 'LUMENOS-GC520-SESSION-1\nuid=1000\npid=4242\nstart_ticks=987654\n')
        # Mirror of gp_parse_session in gc520-runtime/src/policy.c
        self.assertRegex(text, r'\ALUMENOS-GC520-SESSION-1\nuid=1000\npid=[1-9][0-9]*\nstart_ticks=[1-9][0-9]*\n\Z')
        self.assertEqual(self.receipt.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.receipt.parent.stat().st_mode & 0o777, 0o755)
        self.assertLessEqual(len(text), 256)

    def test_policy_parser_constants_match(self):
        source = (REPO / 'gc520-runtime/src/policy.c').read_text()
        self.assertIn('"LUMENOS-GC520-SESSION-1\\nuid=1000\\npid="', source)
        self.assertIn('"start_ticks="', source)
        self.assertIn('/run/lumenos/gc520/session', source)
        self.assertEqual(str(S.RECEIPT), '/run/lumenos/gc520/session')

    def test_refuses_stale_or_foreign_compositor(self):
        for change in ({'state': 'starting'}, {'boot_id': 'OLD'}, {'uid': 0}, {'starttime': '1'}):
            with self.subTest(change=change):
                self.status.write_text(json.dumps({**self.record, **change}))
                with self.assertRaises(ValueError):
                    self.write()
        self.status.write_text(json.dumps(self.record))
        other = self.root / 'other'; other.write_text('')
        (self.proc / '4242/exe').unlink(); (self.proc / '4242/exe').symlink_to(other)
        with self.assertRaisesRegex(ValueError, 'not Weston'):
            self.write()
        self.assertFalse(self.receipt.exists())

    def test_binds_actual_process_not_the_record(self):
        import os
        if os.geteuid() != 1000:
            self.skipTest('socket owner check needs uid 1000 to fake')
        for name, text, error in (('status', 'Uid:\t0\t0\t0\t0\n', 'actually run'),
                                  ('status', 'Uid:\t1000\t0\t1000\t1000\n', 'actually run'),
                                  ('cgroup', '0::/user.slice/user-1000.slice/session-3.scope\n', 'cgroup'),
                                  ('cgroup', '0::/system.slice/lumenos-compositor.service-evil\n', 'cgroup')):
            with self.subTest(name=name, text=text):
                original = (self.proc / '4242' / name).read_text()
                (self.proc / '4242' / name).write_text(text)
                with self.assertRaisesRegex(ValueError, error):
                    self.write()
                (self.proc / '4242' / name).write_text(original)
        self.sock.unlink(); self.sock.write_text('')
        with self.assertRaisesRegex(ValueError, 'socket'):
            self.write()

    def test_clear_removes_receipt(self):
        self.write()
        S.clear(self.receipt)
        self.assertFalse(self.receipt.exists())
        S.clear(self.receipt)   # idempotent

    def test_image_ships_enable_marker_and_bound_unit(self):
        marker = REPO / 'rootfs/overlay/etc/lumenos/gc520/enable-player-prototype'
        self.assertEqual(marker.read_bytes(), b'enabled\n')
        unit = (REPO / 'rootfs/overlay/etc/systemd/system/lumenos-gc520-session.service').read_text().splitlines()
        for line in ('BindsTo=lumenos-compositor.service', 'After=lumenos-compositor.service',
                     'ExecStop=/usr/local/sbin/lumenos-gc520-session clear', 'WantedBy=lumenos-compositor.service'):
            self.assertIn(line, unit)


if __name__ == '__main__':
    unittest.main()
