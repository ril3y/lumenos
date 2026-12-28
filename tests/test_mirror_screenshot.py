"""scripts/debug/mirror-screenshot.sh with a fake ssh: success, and failures that leave nothing behind."""
import os
import pathlib
import shutil
import stat
import struct
import subprocess
import tempfile
import unittest
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "debug" / "mirror-screenshot.sh"


def png_1x1():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)  # 1x1 RGB
    idat = zlib.compress(b"\x00\x00\x00\x00")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


PNG = png_1x1()


class MirrorScreenshot(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.tmp / "png").write_bytes(PNG)
        self.out = self.tmp / "out"
        self.out.mkdir()

    def fake(self, name, body):
        f = self.bin / name
        f.write_text("#!/bin/sh\n" + body)
        f.chmod(f.stat().st_mode | stat.S_IEXEC)

    def run_script(self, env=None, target="shot.png"):
        e = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", MIRROR="mirror-test",
                 FIXTURE=str(self.tmp / "png"), OUT=str(self.out))
        e.update(env or {})
        return subprocess.run(["bash", str(SCRIPT), str(self.out / target)], env=e, capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=60)

    def names(self):
        return sorted(p.name for p in self.out.iterdir())

    def test_fixture_is_a_real_png(self):
        self.assertTrue(PNG.startswith(b"\x89PNG") and b"IDAT" in PNG)
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        (self.tmp / "check.png").write_bytes(PNG)
        with Image.open(self.tmp / "check.png") as im:
            im.load()
            self.assertEqual(im.size, (1, 1))

    def test_success_publishes_private_png_and_no_temp(self):
        self.fake("ssh", 'cat "$FIXTURE"\n')
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.out / "shot.png").read_bytes(), PNG)
        self.assertEqual(self.names(), ["shot.png"])
        self.assertEqual(stat.S_IMODE((self.out / "shot.png").stat().st_mode), 0o600)

    def test_remote_failure_leaves_nothing(self):
        self.fake("ssh", 'echo "sudo: a password is required" >&2; exit 1\n')
        r = self.run_script()
        self.assertEqual(r.returncode, 1)
        self.assertIn("capture failed", r.stderr)
        self.assertEqual(self.names(), [])

    def test_partial_stream_then_disconnect_leaves_nothing(self):
        self.fake("ssh", 'head -c 20 "$FIXTURE"; exit 255\n')
        r = self.run_script()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.names(), [])

    def test_truncated_png_with_success_exit_is_discarded(self):
        self.fake("ssh", 'head -c 30 "$FIXTURE"\n')
        r = self.run_script()
        self.assertEqual(r.returncode, 1)
        self.assertIn("PNG", r.stderr)
        self.assertEqual(self.names(), [])

    def test_local_sink_failure_is_refused(self):
        # The sink writes the whole image and then fails (like a full disk on close): not accepted.
        self.fake("ssh", 'cat "$FIXTURE"\n')
        self.fake("head", 'cat; exit 1\n')
        r = self.run_script()
        self.assertEqual(r.returncode, 1)
        self.assertIn("could not save", r.stderr)
        self.assertEqual(self.names(), [])

    def test_oversize_capture_is_discarded(self):
        self.fake("ssh", 'cat "$FIXTURE"; head -c 34000000 /dev/zero\n')
        r = self.run_script()
        self.assertEqual(r.returncode, 1)
        self.assertIn("larger than", r.stderr)
        self.assertEqual(self.names(), [])

    def test_existing_destination_is_not_touched(self):
        self.fake("ssh", 'cat "$FIXTURE"\n')
        (self.out / "shot.png").write_bytes(b"keep me")
        r = self.run_script()
        self.assertEqual(r.returncode, 2)
        self.assertEqual((self.out / "shot.png").read_bytes(), b"keep me")
        self.assertEqual(self.names(), ["shot.png"])

    def test_directory_created_during_capture_is_not_entered(self):
        self.fake("ssh", 'mkdir "$OUT/shot.png"; cat "$FIXTURE"\n')
        r = self.run_script()
        self.assertEqual(r.returncode, 2)
        self.assertEqual(list((self.out / "shot.png").iterdir()), [])
        self.assertEqual(self.names(), ["shot.png"])

    def test_symlink_created_during_capture_is_not_followed(self):
        victim = self.tmp / "victim"
        victim.write_bytes(b"untouched")
        self.fake("ssh", f'ln -s "{victim}" "$OUT/shot.png"; cat "$FIXTURE"\n')
        r = self.run_script()
        self.assertEqual(r.returncode, 2)
        self.assertEqual(victim.read_bytes(), b"untouched")
        self.assertTrue((self.out / "shot.png").is_symlink())
        self.assertEqual(self.names(), ["shot.png"])

    def test_requires_explicit_target_and_known_sudo_mode(self):
        self.fake("ssh", 'cat "$FIXTURE"\n')
        self.assertNotEqual(self.run_script(env={"MIRROR": ""}).returncode, 0)
        r = self.run_script(env={"MIRROR_SUDO": "maybe"})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.names(), [])

    def test_streamed_command_writes_no_remote_file(self):
        self.fake("ssh", 'printf "%s" "$@" > "$FIXTURE.cmd"; cat "$FIXTURE"\n')
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        sent = (self.tmp / "png.cmd").read_text()
        self.assertIn("image2pipe -c:v png -", sent)
        self.assertIn("expected exactly one connected LVDS display", sent)
        self.assertIn("unsupported weston transform", sent)
        self.assertNotIn("/tmp/", sent)
        self.assertNotIn("chown", sent)


if __name__ == "__main__":
    unittest.main()
