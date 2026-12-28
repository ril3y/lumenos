"""scripts/debug/mirror-screenshot.sh with a fake ssh: success, failures leave nothing behind."""
import os
import pathlib
import stat
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "debug" / "mirror-screenshot.sh"
PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + b"\x00" * 17 +
       b"\x00\x00\x00\x00IEND\xaeB`\x82")


class MirrorScreenshot(unittest.TestCase):
    def run_with(self, ssh_body, out_name="shot.png", env=None, precreate=False):
        tmp = pathlib.Path(tempfile.mkdtemp())
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "ssh"
        fake.write_text("#!/bin/sh\n" + ssh_body)
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        (tmp / "png").write_bytes(PNG)
        out = tmp / "out"
        out.mkdir()
        target = out / out_name
        if precreate:
            target.write_bytes(b"keep me")
        e = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", MIRROR="mirror-test", FIXTURE=str(tmp / "png"))
        e.update(env or {})
        r = subprocess.run(["bash", str(SCRIPT), str(target)], env=e, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=30)
        return r, out, target

    def test_success_publishes_png_and_no_temp(self):
        r, out, target = self.run_with('cat "$FIXTURE"\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(target.read_bytes(), PNG)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["shot.png"])
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)

    def test_remote_failure_leaves_nothing(self):
        r, out, _ = self.run_with('echo "sudo: a password is required" >&2; exit 1\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("capture failed", r.stderr)
        self.assertEqual(list(out.iterdir()), [])

    def test_partial_stream_then_disconnect_leaves_nothing(self):
        r, out, _ = self.run_with('head -c 20 "$FIXTURE"; exit 255\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(list(out.iterdir()), [])

    def test_truncated_png_with_success_exit_is_discarded(self):
        r, out, _ = self.run_with('head -c 30 "$FIXTURE"\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("complete PNG", r.stderr)
        self.assertEqual(list(out.iterdir()), [])

    def test_existing_destination_is_not_touched(self):
        r, out, target = self.run_with('cat "$FIXTURE"\n', precreate=True)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(target.read_bytes(), b"keep me")
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["shot.png"])

    def test_requires_explicit_target_and_known_sudo_mode(self):
        r, _, _ = self.run_with('cat "$FIXTURE"\n', env={"MIRROR": ""})
        self.assertNotEqual(r.returncode, 0)
        r, out, _ = self.run_with('cat "$FIXTURE"\n', env={"MIRROR_SUDO": "maybe"})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(list(out.iterdir()), [])

    def test_remote_script_refuses_ambiguity_and_writes_no_remote_file(self):
        # The command sent to ssh must stream to stdout, never name a remote file.
        r, _, _ = self.run_with('printf "%s" "$@" > "$FIXTURE.cmd"; cat "$FIXTURE"\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        sent = next(pathlib.Path(r.stdout.strip()).parents[1].glob("png.cmd")).read_text()
        self.assertIn("image2pipe -c:v png -", sent)
        self.assertIn("expected exactly one connected LVDS display", sent)
        self.assertIn("unsupported weston transform", sent)
        self.assertNotIn("/tmp/", sent)
        self.assertNotIn("chown", sent)


if __name__ == "__main__":
    unittest.main()
