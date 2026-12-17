"""Wrapper contract/error tests. Mounts/subprocesses are mocked; no device access."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch, Mock

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("amp_installer", REPO / "scripts/amp/install-amp-firmware.py")
AMP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AMP)


class AmpInstaller(unittest.TestCase):
    def setUp(self):
        self.bound = 3262
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / "tables"
        self.gen = self.out / ("gen-" + "a" * 16 + "-fixture")
        self.gen.mkdir(parents=True)
        (self.out / "current").symlink_to(self.gen.name)
        kernel = bytearray(16384)
        kernel[56:60] = b"ARM\x64"
        self.payloads = {}
        roles = {}
        base = 0xFFFF800010000000
        for index, (role, (name, sym, address)) in enumerate(AMP.ROLES.items()):
            off = 1024 + index * 4096
            data = bytes([index + 1]) * self.bound
            kernel[off:off + self.bound] = data
            (self.gen / name).write_bytes(data)
            self.payloads[name] = data
            roles[role] = {"firmware_name": name, "symbol": sym, "i2c_address": address,
                           "replay_bytes": self.bound, "source_extent_bytes": 4096, "sha256": AMP.sha(data),
                           "kernel_file_offset": hex(off), "boot_a_file_offset": hex(2048 + off),
                           "symbol_virtual_address": hex(base + off)}
        kernel[12000:12228] = b"C" * 228
        self.fp = AMP.sha(kernel[12000:12228])
        boot = bytearray(2048)
        boot[:8] = b"ANDROID!"
        struct.pack_into("<10I", boot, 8, len(kernel), 0, 0, 0, 0, 0, 0, 2048, 1, 0)
        self.boot = bytes(boot + kernel)
        _, hdr = AMP.source_info(self.boot)
        self.manifest = {
            "identity": {"profile_id": "mirror-v1.1-tas5806", "profile_sha256": AMP.PINS["profile"],
                         "tool_sha256": AMP.PINS["extractor"], "vendor_parser_sha256": AMP.PINS["parser"],
                         "tool_version": "0.4.0", "capture_id": "fixture", "consumer_decoder_sha256": AMP.PINS["decoder"]},
            "source": {"boot_a_sha256": AMP.sha(self.boot), "kernel_sha256": AMP.sha(kernel),
                       "android_header": hdr, "kernel_virtual_base": hex(base)},
            "consumer_proof": {"consumer_file_offset": hex(12000), "function_length": 228,
                               "function_fingerprint_sha256": self.fp,"decoder":"bounded-aarch64-semantic-v1","stride":2,"replay_bound":self.bound,
                               "role_binding": {r: m["symbol_virtual_address"] for r, m in roles.items()}},
            "replay": {"stride": 2, "bound": self.bound}, "roles": roles}
        self.producer = {**json.loads(json.dumps({key:self.manifest[key] for key in ("roles","consumer_proof","replay","identity")})), "published":str(self.gen)}
        self.save_manifest()

    def save_manifest(self):
        (self.gen / "amp-manifest.json").write_text(json.dumps(self.manifest))

    def verify(self, capture="fixture"):
        return AMP.verified_generation(self.out, self.boot, capture, self.producer)

    def test_one_committed_generation_with_source_bound_bytes(self):
        data, digest = self.verify()
        self.assertEqual(data, self.payloads)
        self.assertEqual(len(digest), 64)
        (self.out / "current").unlink()
        with self.assertRaises(AMP.AudioUnavailable):
            self.verify()  # complete gen-* is NOT a success without current

    def test_current_symlink_escape_and_unavailable_conflict(self):
        (self.out / "current").unlink()
        (self.out / "current").symlink_to("../escape")
        with self.assertRaises(AMP.Refused):
            self.verify()
        (self.out / "current").unlink()
        (self.out / "current").symlink_to(self.gen.name)
        (self.out / "audio-unavailable.json").write_text("{}")
        with self.assertRaises(AMP.AudioUnavailable):
            self.verify()

    def test_all_invocation_identity_fields_and_capture_refuse_changes(self):
        for key in list(self.manifest["identity"]):
            old = self.manifest["identity"][key]
            self.manifest["identity"][key] = "wrong"
            self.save_manifest()
            with self.subTest(key=key), self.assertRaisesRegex(AMP.Refused, "identity"):
                self.verify()
            self.manifest["identity"][key] = old
        self.save_manifest()
        with self.assertRaises(AMP.Refused):
            self.verify("different-capture")

    def test_public_profile_strings_do_not_admit_changed_payload(self):
        role = self.manifest["roles"]["tweeters"]
        name = role["firmware_name"]
        forged = b"X" * self.bound
        (self.gen / name).write_bytes(forged)
        role["sha256"] = AMP.sha(forged)
        self.save_manifest()
        with self.assertRaisesRegex(AMP.Refused, "producer|captured source"):
            self.verify()

    def test_fully_relabelled_role_swap_still_differs_from_trusted_producer(self):
        # A self-consistent candidate can retain every public pin while swapping
        # offsets/data/pointers. The producer pipe, outside that candidate, binds
        # the original full role records and rejects the inversion.
        tweeters, woofers = self.manifest["roles"]["tweeters"], self.manifest["roles"]["woofers"]
        for field in ("kernel_file_offset", "boot_a_file_offset", "symbol_virtual_address", "sha256"):
            tweeters[field], woofers[field] = woofers[field], tweeters[field]
        for role in AMP.ROLES:
            self.manifest["consumer_proof"]["role_binding"][role] = self.manifest["roles"][role]["symbol_virtual_address"]
        a, b = AMP.ROLES["tweeters"][0], AMP.ROLES["woofers"][0]
        (self.gen / a).write_bytes(self.payloads[b])
        (self.gen / b).write_bytes(self.payloads[a])
        self.save_manifest()
        with self.assertRaisesRegex(AMP.Refused, "producer"):
            self.verify()

    def test_current_cannot_switch_to_a_different_generation_after_producer(self):
        other = self.out / ("gen-" + "b" * 16 + "-other")
        other.mkdir()
        (self.out / "current").unlink()
        (self.out / "current").symlink_to(other.name)
        with self.assertRaisesRegex(AMP.Refused, "producer"):
            self.verify()

    def test_role_name_length_address_source_and_pointer_refuse(self):
        meta = self.manifest["roles"]["woofers"]
        for key, bad in (("firmware_name", "../escape"), ("replay_bytes", 3264),
                         ("i2c_address", "0x2c"), ("symbol", "registers_tweeters"),
                         ("kernel_file_offset", "0xffffff"), ("symbol_virtual_address", "0x0")):
            old = meta[key]
            meta[key] = bad
            self.save_manifest()
            with self.subTest(key=key), self.assertRaises(AMP.Refused):
                self.verify()
            meta[key] = old
        self.manifest["source"]["kernel_sha256"] = "0" * 64
        self.save_manifest()
        with self.assertRaisesRegex(AMP.Refused, "source"):
            self.verify()

    def test_payload_symlink_and_duplicate_manifest_keys_refused(self):
        p = self.gen / AMP.ROLES["woofers"][0]
        p.unlink()
        p.symlink_to(self.root / "outside")
        with self.assertRaises(OSError):
            self.verify()
        (self.gen / "amp-manifest.json").write_text('{"identity":{},"identity":{}}')
        with self.assertRaisesRegex(AMP.Refused, "duplicate"):
            self.verify()

    def test_reviewed_tool_pin_and_private_invocation_copy(self):
        inputs = AMP.trusted_inputs(REPO / "scripts/amp/extract-amp-profile.py", REPO / "profiles/mirror-v1.1-tas5806.json")
        work = self.root / "invoke"
        work.mkdir()
        fake = Mock(return_value=Mock(returncode=2, stdout="", stderr="unsupported"))
        with self.assertRaises(AMP.AudioUnavailable):
            AMP.run_extractor(inputs, self.root / "boot.img", work, "fixture", run=fake)
        command = fake.call_args.args[0]
        self.assertIn("-I", command)
        self.assertEqual(AMP.sha((work / "trusted/extract-amp-profile.py").read_bytes()), AMP.PINS["extractor"])

    def prepare_fs(self):
        fs = self.root / "fs"
        (fs / "usr/lib/firmware").mkdir(parents=True)
        (fs / "lib").symlink_to("usr/lib")
        work = self.root / "preimages"
        work.mkdir()
        return fs, work

    def test_install_pair_and_preimages_then_fresh_verify(self):
        fs, work = self.prepare_fs()
        for name in self.payloads:
            (fs / "usr/lib/firmware" / name).write_bytes(b"old")
        AMP.install_pair(fs, self.payloads, work, owner=(os.geteuid(), os.getegid()))
        AMP.verify_pair(fs, self.payloads)
        for name in self.payloads:
            self.assertEqual((work / ("preimage-" + name)).read_bytes(), b"old")
        self.assertEqual(list((fs / "usr/lib/firmware").glob(".*")), [])

    def test_destination_symlink_refuses_before_replacing_other_role(self):
        fs, work = self.prepare_fs()
        outside = self.root / "sentinel"
        outside.write_bytes(b"unchanged")
        (fs / "usr/lib/firmware" / AMP.ROLES["woofers"][0]).symlink_to(outside)
        with self.assertRaises(OSError):
            AMP.install_pair(fs, self.payloads, work, owner=(os.geteuid(), os.getegid()))
        self.assertEqual(outside.read_bytes(), b"unchanged")
        self.assertFalse((fs / "usr/lib/firmware" / AMP.ROLES["tweeters"][0]).exists())

    def test_mount_failure_marks_mutation_before_attempt_and_cleans_up(self):
        work = self.root / "provision"
        work.mkdir()
        marked = []
        def attempt(*args, **kwargs):
            self.assertEqual(marked, [True])
            raise OSError("mount failed after possible mutation")
        with patch.object(AMP, "mount_root", side_effect=attempt), patch.object(AMP, "unmount_root") as cleanup:
            with self.assertRaises(OSError):
                AMP.provision(Mock(), {}, self.payloads, work, lambda: marked.append(True))
        cleanup.assert_called_once()

    def test_sync_failure_still_attempts_checked_unmount(self):
        run = Mock(side_effect=[OSError("sync failed"), None])
        with self.assertRaises(RuntimeError):
            AMP.unmount_root(self.root, run=run)
        self.assertEqual(run.call_args_list[1].args[0][0], "umount")

    def test_mid_pair_replace_can_be_partial_and_retains_both_preimages(self):
        fs, work = self.prepare_fs()
        for name in self.payloads:
            (fs / "usr/lib/firmware" / name).write_bytes(b"old")
        original = os.replace
        calls = []
        def replace(*args, **kwargs):
            calls.append(args)
            if len(calls) == 2:
                raise OSError("second publication failed")
            return original(*args, **kwargs)
        with patch.object(AMP.os, "replace", side_effect=replace), self.assertRaises(OSError):
            AMP.install_pair(fs, self.payloads, work, owner=(os.geteuid(), os.getegid()))
        first, second = sorted(self.payloads)
        self.assertEqual((fs / "usr/lib/firmware" / first).read_bytes(), self.payloads[first])
        self.assertEqual((fs / "usr/lib/firmware" / second).read_bytes(), b"old")
        for name in self.payloads:
            self.assertEqual((work / ("preimage-" + name)).read_bytes(), b"old")

    def test_unclean_or_wrong_root_refuses_before_mount(self):
        sb = bytearray(2048)
        sb[1024 + 56:1024 + 58] = b"\x53\xef"
        sb[1024 + 120:1024 + 130] = b"MIRRORROOT"
        struct.pack_into("<I", sb, 1024 + 4, 1)
        root = {"offset": 0, "bytes": len(sb)}
        with self.assertRaises(AMP.Refused):
            AMP.check_clean_root(io.BytesIO(sb), root, len(sb))
        struct.pack_into("<H", sb, 1024 + 58, 1)
        AMP.check_clean_root(io.BytesIO(sb), root, len(sb))
        struct.pack_into("<I", sb, 1024 + 96, 4)
        with self.assertRaises(AMP.Refused):
            AMP.check_clean_root(io.BytesIO(sb), root, len(sb))

    def test_mount_receives_held_fd_and_fixed_extent_options(self):
        stream = Mock()
        stream.fileno.return_value = 17
        run = Mock()
        AMP.mount_root(stream, {"offset": 4096, "bytes": 8192}, self.root, False, run=run)
        command = run.call_args.args[0]
        self.assertIn("--no-canonicalize", command)
        self.assertIn(f"/proc/{os.getpid()}/fd/17", command)
        self.assertIn("rw,noload,nodev,nosuid,noexec,offset=4096,sizelimit=8192", command)

    def test_realistic_sysfs_files_and_holders_fail_closed(self):
        sys = self.root / "sys"
        disk = sys / "8:32"
        (disk / "holders").mkdir(parents=True)
        (disk / "dev").write_text("8:32\n")
        (disk / "alignment_offset").write_text("0\n")  # ENOTDIR is NOT a partition
        part = disk / "sdc9"
        (part / "holders").mkdir(parents=True)
        (part / "dev").write_text("8:41\n")
        (part / "partition").write_text("9\n")
        mounts = self.root / "mountinfo"
        mounts.write_text("42 1 0:27 / /proc rw - proc proc rw\n")
        swaps = self.root / "swaps"
        swaps.write_text("Filename Type Size Used Priority\n")
        ident = {"kind": "block", "devnum": os.makedev(8, 32)}
        AMP.refuse_active_block(ident, self.root, sys, mounts, swaps)
        (part / "holders" / "dm-0").write_text("")
        with self.assertRaisesRegex(AMP.Refused, "holders"):
            AMP.refuse_active_block(ident, self.root, sys, mounts, swaps)
        (part / "holders" / "dm-0").unlink()
        mounts.write_text("42 1 8:41 / /alias rw - ext4 /dev/by-uuid/alias rw\n")
        with self.assertRaisesRegex(AMP.Refused, "mounted"):
            AMP.refuse_active_block(ident, self.root, sys, mounts, swaps)

    def test_main_post_mutation_exception_is_incomplete_nonzero(self):
        image = self.root / "disk.img"
        image.write_bytes(b"not read, all device functions mocked")
        work = self.root / "attempts"
        work.mkdir(mode=0o700)
        def fail(stream, root, payloads, directory, mark_mutation):
            mark_mutation()
            raise SystemExit("short read after mutation")
        with patch.object(AMP, "require_write_privilege"), patch.object(AMP, "trusted_inputs", return_value={}), \
             patch.object(AMP, "read_gpt", return_value={"boot_a": {}, "userdata": {}}), \
             patch.object(AMP, "snapshot_boot", return_value=b"captured"), \
             patch.object(AMP, "run_extractor", return_value=(self.out, self.producer)), \
             patch.object(AMP, "verified_generation", return_value=(self.payloads, "a" * 64)), \
             patch.object(AMP, "check_clean_root"), patch.object(AMP, "provision", side_effect=fail), \
             contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = AMP.main([str(image), "--work-dir", str(work), "--write"])
        self.assertEqual(code, 3)
        self.assertIn("INCOMPLETE", out.getvalue() + err.getvalue())
        rec = json.loads(next(work.glob("capture-*/receipt.json")).read_text())
        self.assertEqual(rec["state"], "INCOMPLETE")


if __name__ == "__main__":
    unittest.main()
