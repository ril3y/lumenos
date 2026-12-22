"""No DRM/VT/service operations: pure log/sysfs/session fixtures and mocked child."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
LOADER = importlib.machinery.SourceFileLoader("compositor_gate", str(ROOT / "rootfs/overlay/usr/local/sbin/mirror-compositor"))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
GATE = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(GATE)
GOOD = "Loading module '/usr/lib/aarch64-linux-gnu/libweston-14/gl-renderer.so'\nGL renderer: Vivante GC600 rev 0x5421\n"


class CompositorGate(unittest.TestCase):
    def setUp(self):
        selected=patch.object(GATE,'read_graphics_profile',return_value={'id':'stock','environment':{},'mappings':{}})
        selected.start();self.addCleanup(selected.stop)
        mappings=patch.object(GATE,'mapped_libraries',return_value={})
        mappings.start();self.addCleanup(mappings.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_positive_renderer_and_normal_pixman_version_line(self):
        self.assertIn("GC600", GATE.renderer_from_log("Pixman version: 0.44.0\n" + GOOD))

    def test_software_unknown_and_changing_renderer_rejected(self):
        for text in (GOOD + "llvmpipe\n", GOOD + "softpipe\n", GOOD + "swrast\n",
                     GOOD + "Loading pixman-renderer.so\n", GOOD.replace("GC600", "GC520"),
                     GOOD + "GL renderer: Other GPU\n"):
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                GATE.renderer_from_log(text)

    def test_missing_positive_evidence_is_not_ready(self):
        self.assertIsNone(GATE.renderer_from_log("EGL vendor: Mesa Project\n"))
        self.assertIsNone(GATE.renderer_from_log("GL renderer: Vivante GC600\n"))
        self.assertIsNone(GATE.renderer_from_log("GL renderer: Vivante GC6"))

    def test_vt_activation_uses_mocked_ioctl_and_deadline(self):
        path = self.root / "tty-fixture"
        path.write_bytes(b"")
        opener = lambda *_: os.open(path, os.O_RDWR)
        ioctl = Mock()
        with patch.object(GATE.os, "geteuid", return_value=0):
            GATE.activate_vt(2, opener=opener, ioctl=ioctl, read_active=lambda: "tty2")
            self.assertEqual(ioctl.call_args.args[1:], (0x5606, 2))
            with patch.object(GATE.time, "monotonic", side_effect=[0, 6]), self.assertRaisesRegex(RuntimeError, "active"):
                GATE.activate_vt(2, opener=opener, ioctl=ioctl, read_active=lambda: "tty1")

    def card(self, number):
        sys = self.root / "sys"
        card = sys / f"card{number}"
        card.mkdir(parents=True)
        platform = self.root / f"platform/32e00000.lcdif/{number}"
        platform.mkdir(parents=True)
        driver = self.root / "drivers/mxsfb-drm"
        driver.mkdir(parents=True, exist_ok=True)
        (platform / "driver").symlink_to(driver)
        # Real sysfs device path contains exact platform component.
        (card / "device").symlink_to(platform)
        connector = sys / f"card{number}-LVDS-1"
        connector.mkdir()
        (connector / "status").write_text("connected\n")
        dev = self.root / "dev"
        (dev / "by-path").mkdir(parents=True, exist_ok=True)
        (dev / f"card{number}").touch()
        alias = dev / "by-path/platform-32e00000.lcdif-card"
        if not alias.is_symlink():
            alias.symlink_to(f"../card{number}")
        return sys

    def test_card_number_is_discovered_not_fixed(self):
        sys = self.card(7)
        device, _ = GATE.select_lcdif(sys, self.root / "dev")
        self.assertEqual(device.name, "card7")
        self.card(8)
        with self.assertRaisesRegex(RuntimeError, "exactly one"):
            GATE.select_lcdif(sys, self.root / "dev")

    def test_lcdif_by_path_alias_is_required_and_must_match(self):
        sys = self.card(0)
        alias = self.root / "dev/by-path/platform-32e00000.lcdif-card"
        alias.unlink()
        with self.assertRaisesRegex(RuntimeError, "by-path"):
            GATE.select_lcdif(sys, self.root / "dev")
        other = self.root / "dev/card1"
        other.touch()
        alias.symlink_to("../card1")
        with self.assertRaisesRegex(RuntimeError, "by-path"):
            GATE.select_lcdif(sys, self.root / "dev")

    def test_local_active_session_and_private_runtime_required(self):
        runtime = self.root / "runtime"
        runtime.mkdir(mode=0o700)
        env = {"XDG_SESSION_ID": "c7", "XDG_RUNTIME_DIR": str(runtime)}
        uid = os.geteuid()
        # Use actual directory owner; root test runners are checked separately.
        with patch.object(GATE.os, "geteuid", return_value=1000):
            with self.assertRaises(RuntimeError):
                GATE.validate_session({}, uid=1000)
        reply = "Active=yes\nRemote=no\nSeat=seat0\nTTY=tty2\nUser=" + str(uid) + "\n"
        run = Mock(return_value=subprocess.CompletedProcess([], 0, reply, ""))
        if uid:
            self.assertEqual(GATE.validate_session(env, run=run, uid=uid), runtime)
            run.return_value.stdout = reply.replace("Remote=no", "Remote=yes")
            with self.assertRaises(RuntimeError):
                GATE.validate_session(env, run=run, uid=uid)
        with self.assertRaisesRegex(RuntimeError, "not root"):
            GATE.validate_session(env, run=run, uid=0)

    def test_status_is_replaced_and_bound_to_new_run(self):
        GATE.write_status(self.root, {"state": "ready", "run_id": "old"})
        GATE.write_status(self.root, {"state": "starting", "run_id": "new"})
        self.assertEqual(json.loads((self.root / "status.json").read_text()), {"state": "starting", "run_id": "new"})
        self.assertEqual(list(self.root.glob(".status-*")), [])

    def test_stale_ready_or_process_generation_refused_by_health(self):
        (self.root / "status.json").write_text(json.dumps({"state": "stopped"}))
        with self.assertRaises(RuntimeError):
            GATE.health(self.root)
        record = {"state": "ready", "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                  "pid": 12345, "starttime": "old"}
        (self.root / "status.json").write_text(json.dumps(record))
        with patch.object(GATE, "process_start", return_value="new"), self.assertRaisesRegex(RuntimeError, "generation"):
            GATE.health(self.root)

    def test_environment_does_not_inherit_software_override_or_notify_socket(self):
        with patch.dict(os.environ, {"GALLIUM_DRIVER": "llvmpipe", "MESA_LOADER_DRIVER_OVERRIDE": "bad",
                                     "WAYLAND_SOCKET": "7", "NOTIFY_SOCKET": "/bad"}):
            env = GATE.clean_environment(self.root)
        for name in ("GALLIUM_DRIVER", "MESA_LOADER_DRIVER_OVERRIDE", "WAYLAND_SOCKET", "NOTIFY_SOCKET"):
            self.assertNotIn(name, env)

    def test_supervisor_timeout_never_notifies_and_kills_mock_child(self):
        runtime = self.root / "runtime"
        runtime.mkdir()
        dev = self.root / "kms"
        dev.write_text("fixture, never opened")
        reader, writer = os.pipe()
        self.addCleanup(os.close, writer)
        child = Mock(pid=12345, stdout=os.fdopen(reader, "rb", buffering=0))
        child.poll.return_value = None
        original = Path.stat

        def metadata(path, *args, **kwargs):
            if path == dev:
                return SimpleNamespace(st_mode=0o020600, st_rdev=os.makedev(226, 9))
            return original(path, *args, **kwargs)
        os.chmod(self.root, 0o700)
        with patch.object(GATE, "validate_session", return_value=runtime), \
             patch.object(GATE, "select_lcdif", return_value=(dev, self.root)), \
             patch.object(GATE.subprocess, "Popen", return_value=child), \
             patch.object(GATE, "process_start", return_value="start"), \
             patch.object(GATE, "notify") as notified, \
             patch.object(GATE, "STARTUP_SECONDS", -1), patch.object(Path, "stat", metadata):
            self.assertEqual(GATE.supervise(self.root), 1)
        self.assertEqual(json.loads((self.root / "status.json").read_text())["state"], "failed")
        notified.assert_not_called()
        child.terminate.assert_called_once()

    def weston_command(self, marker):
        runtime = self.root / "runtime"
        runtime.mkdir()
        dev = self.root / "kms"
        dev.write_text("fixture, never opened")
        reader, writer = os.pipe()
        self.addCleanup(os.close, writer)
        child = Mock(pid=12345, stdout=os.fdopen(reader, "rb", buffering=0))
        child.poll.return_value = None
        original = Path.stat

        def metadata(path, *args, **kwargs):
            if path == dev:
                return SimpleNamespace(st_mode=0o020600, st_rdev=os.makedev(226, 9))
            return original(path, *args, **kwargs)
        os.chmod(self.root, 0o700)
        with patch.object(GATE, "validate_session", return_value=runtime), \
             patch.object(GATE, "select_lcdif", return_value=(dev, self.root)), \
             patch.object(GATE.subprocess, "Popen", return_value=child) as popen, \
             patch.object(GATE, "process_start", return_value="start"), \
             patch.object(GATE, "notify"), patch.object(GATE, "DEBUG_SCREENSHOTS", str(marker)), \
             patch.object(GATE, "STARTUP_SECONDS", -1), patch.object(Path, "stat", metadata):
            GATE.supervise(self.root)
        return popen.call_args.args[0]

    def test_release_weston_has_no_debug_protocol(self):
        self.assertNotIn("--debug", self.weston_command(self.root / "absent"))

    def test_debug_marker_enables_weston_screenshots(self):
        marker = self.root / "debug-screenshots"
        marker.write_text("debug\n")
        command = self.weston_command(marker)
        self.assertEqual(command[0], "/usr/bin/weston")
        self.assertEqual(command[-1], "--debug")

    def test_symlinked_debug_marker_is_ignored(self):
        target = self.root / "elsewhere"
        target.write_text("debug\n")
        marker = self.root / "debug-screenshots"
        marker.symlink_to(target)
        self.assertNotIn("--debug", self.weston_command(marker))

    def test_child_exit_after_ready_invalidates_receipt(self):
        runtime = self.root / "runtime"
        runtime.mkdir()
        dev = self.root / "kms"
        dev.write_text("not a device")
        (self.root / "enabled").write_text("enabled\n")
        reader, writer = os.pipe()
        os.write(writer, GOOD.encode())
        os.close(writer)
        child = Mock(pid=12345, stdout=os.fdopen(reader, "rb", buffering=0), returncode=0)
        child.poll.side_effect = [None, None, 0, 0]
        original = Path.stat

        def metadata(path, *args, **kwargs):
            if path == dev:
                return SimpleNamespace(st_mode=0o020600, st_rdev=os.makedev(226, 9))
            if path == runtime / GATE.SOCKET:
                return SimpleNamespace(st_mode=0o140600, st_uid=os.geteuid())
            return original(path, *args, **kwargs)
        os.chmod(self.root, 0o700)
        with patch.object(GATE, "validate_session", return_value=runtime), \
             patch.object(GATE, "select_lcdif", return_value=(dev, self.root)), \
             patch.object(GATE.subprocess, "Popen", return_value=child), \
             patch.object(GATE, "process_start", return_value="start"), \
             patch.object(GATE, "live_devices", return_value=[{"devnum": "226:128"}]), \
             patch.object(GATE, "notify") as notified, patch.object(Path, "stat", metadata):
            self.assertEqual(GATE.supervise(self.root), 1)
        notified.assert_called_once()
        self.assertIn("READY=1", notified.call_args.args[0])
        self.assertEqual(json.loads((self.root / "status.json").read_text())["state"], "failed")

    def test_unit_keeps_network_independent_and_never_restarts(self):
        unit = (ROOT / "rootfs/overlay/etc/systemd/system/lumenos-compositor.service").read_text()
        directives = "\n".join(x for x in unit.splitlines() if not x.startswith("#"))
        for name in ("NetworkManager", "ssh.service", "mirror-firstboot"):
            self.assertNotIn(name, directives)
        self.assertIn("Restart=no", unit)
        self.assertIn("Type=notify", unit)
        self.assertIn("--activate-vt 1", unit)



class GenerationSocket(unittest.TestCase):
    def test_removes_own_crashed_socket_and_lock_only(self):
        import os, socket, stat, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wayland-lumenos"
            server = socket.socket(socket.AF_UNIX); server.bind(str(path)); server.close()
            (Path(tmp) / "wayland-lumenos.lock").write_text("")
            GATE.remove_generation_socket(path)
            self.assertFalse(os.path.lexists(path))
            self.assertFalse(os.path.lexists(str(path) + ".lock"))
            path.write_text("not a socket")     # something else: left for the refusal check
            GATE.remove_generation_socket(path)
            self.assertTrue(path.exists())


class AmbientCapabilities(unittest.TestCase):
    def test_weston_launch_clears_pam_ambient_capabilities_first(self):
        source = (ROOT / "rootfs/overlay/usr/local/sbin/mirror-compositor").read_text()
        body = source[source.index("def supervise("):]
        self.assertLess(body.index("clear_ambient_capabilities()"), body.index("subprocess.Popen(command"))
        GATE.clear_ambient_capabilities()
        import subprocess
        status = subprocess.run(["cat", "/proc/self/status"], capture_output=True, text=True, check=True).stdout
        self.assertIn("CapAmb:\t0000000000000000", status)


if __name__ == "__main__":
    unittest.main()
