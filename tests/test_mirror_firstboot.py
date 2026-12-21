#!/usr/bin/env python3
"""Fault-injection suite for rootfs/overlay/usr/local/sbin/mirror-firstboot.

Mandated by codex-mirror-2's firstboot design review BEFORE any image change. Every
firmware source, device, and subprocess is mocked; no root, block device, mount or
real systemd is touched. The suite asserts the reachability invariants:

  * an OPTIONAL failure (amp/BT/resize) can never prevent CRITICAL completion or the
    network/SSH startup ordering edge from resolving;
  * unknown/mismatched amp bytes are NEVER installed;
  * at most ONE provisioning reboot is ever requested (no loop);
  * secrets are never wiped before critical completion is durably recorded, and the
    wipe resumes after a crash without re-provisioning credentials;
  * a bad SSH key never strands login (password auth is retained, not disabled).

Run:  python3 -I tests/test_mirror_firstboot.py       (or under pytest/unittest)
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, "rootfs/overlay/usr/local/sbin/mirror-firstboot")


def load_module(env):
    """Exec the (extension-less) script as a fresh module so its env-derived path
    constants pick up this test's temp directories."""
    os.environ.update(env)
    loader = importlib.machinery.SourceFileLoader("mfb_under_test", SCRIPT)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class FakeProc:
    """Configurable subprocess.run replacement. Records argv; simulates success,
    per-command failure, and hang (TimeoutExpired)."""

    def __init__(self):
        self.calls = []
        self.fail = set()        # tokens whose presence in argv -> CalledProcessError
        self.hang = set()        # tokens whose presence in argv -> TimeoutExpired
        self.reboots = 0
        self.reboot_fail = False  # systemctl reboot not accepted
        self.privsep_dir = None   # if set, `sshd -t` fails unless this dir exists 0755 root

    def __call__(self, args, check=False, capture_output=False, text=False,
                 input=None, timeout=None):
        args = list(args)   # run() passes a tuple; direct calls pass a list
        self.calls.append(args)
        if args[:3] == ["systemctl", "--no-block", "reboot"]:
            if self.reboot_fail:
                raise subprocess.CalledProcessError(1, args, "", "reboot refused")
            self.reboots += 1
            return subprocess.CompletedProcess(args, 0, "", "")
        for tok in self.hang:
            if tok in args:   # exact arg token, never a path substring
                raise subprocess.TimeoutExpired(args, timeout or 1)
        for tok in self.fail:
            if tok in args:
                if check:
                    raise subprocess.CalledProcessError(1, args, "", "simulated-fail")
                return subprocess.CompletedProcess(args, 1, "", "simulated-fail")
        if args[:2] == ["sshd", "-t"] and self.privsep_dir is not None:
            # Model OpenSSH's privsep precondition: -t fails if /run/sshd is absent or
            # group/world-writable, BEFORE it would validate keys/config.
            ok = (os.path.isdir(self.privsep_dir)
                  and (os.stat(self.privsep_dir).st_mode & 0o022) == 0)
            if not ok:
                if check:
                    raise subprocess.CalledProcessError(
                        255, args, "", "Missing privilege separation directory: %s"
                        % self.privsep_dir)
                return subprocess.CompletedProcess(args, 255, "", "privsep dir")
        out = ""
        if args[0] == "findmnt":
            out = (getattr(self, "root_fstype", "ext4") if "FSTYPE" in args else "/dev/mmcblk2p9") + "\n"
        if args[:2] == ["ssh-keygen", "-l"]:
            # validate the key file: accept only plausible OpenSSH public keys
            keyfile = args[args.index("-f") + 1]
            with open(keyfile) as kf:
                data = kf.read().strip()
            if not data.split(" ")[0].startswith(("ssh-", "ecdsa-", "sk-")):
                if check:
                    raise subprocess.CalledProcessError(255, args, "", "bad key")
                return subprocess.CompletedProcess(args, 255, "", "bad key")
        return subprocess.CompletedProcess(args, 0, out, "")


def make_env():
    base = tempfile.mkdtemp(prefix="mfb-test-")
    d = {name: os.path.join(base, name) for name in
         ("state", "firmware", "amp", "boot", "etc", "home")}
    for p in d.values():
        os.makedirs(p, exist_ok=True)
    # /etc scaffolding apply_config expects
    os.makedirs(os.path.join(d["etc"], "NetworkManager/system-connections"))
    os.makedirs(os.path.join(d["etc"], "ssh/sshd_config.d"))
    with open(os.path.join(d["etc"], "hosts"), "w") as f:
        f.write("127.0.0.1\tlocalhost\n127.0.1.1\told\n")
    d["bootid"] = os.path.join(base, "boot_id")
    set_boot_id(d, "11111111-1111-1111-1111-111111111111")
    env = {
        "MIRROR_STATE_DIR": d["state"], "MIRROR_FIRMWARE_DIR": d["firmware"],
        "MIRROR_AMP_STAGE": d["amp"], "MIRROR_BOOT_MNT": d["boot"],
        "MIRROR_ETC": d["etc"], "MIRROR_HOME": d["home"],
        "MIRROR_BOOTID_PATH": d["bootid"], "MIRROR_RUN_TIMEOUT": "5",
        "MIRROR_RUN_SSHD": os.path.join(base, "run_sshd"),   # NOT pre-created
    }
    return base, d, env


def set_boot_id(d, value):
    with open(d["bootid"], "w") as f:
        f.write(value + "\n")


GOOD_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA user@host"

# Frozen reviewed extractor identity baked into the firstboot trust anchor.
TRUST_PROFILE = "9ffbab081902d3fec32644528d04f15d93e1734c649a8dbdf8615db6caaef6a4"
TRUST_FP = "46ba364fd4d1b42d43483caa7fe97cbbe4feaf8ce2b26501b6b372557cea2d56"


def write_config(boot, **over):
    cfg = {"WIFI_SSID": "net", "WIFI_PASSWORD": "wpa-secret",
           "PASSWORD": "login-secret", "HOSTNAME": "mirror"}
    cfg.update(over)
    lines = ["%s=%s" % (k, v) for k, v in cfg.items() if v is not None] + ["#END"]
    with open(os.path.join(boot, "mirror-config.txt"), "w") as f:
        f.write("\n".join(lines) + "\n")


def fake_vendor(mod, have_wifi=True, have_bt=True, empty_wifi_bin=False):
    """Install a patched _with_vendor_mount that serves a prepared vendor tree."""
    vd = tempfile.mkdtemp(prefix="vendor-")
    brcm = os.path.join(vd, "firmware/brcm")
    os.makedirs(brcm, exist_ok=True)
    def put(path, data):
        with open(path, "wb") as f:
            f.write(data)
    if have_wifi:
        # plausibly-sized blobs so the critical size floors pass (empty handled below)
        sizes = {"brcmfmac43455-sdio.bin": 8192, "brcmfmac43455-sdio.clm_blob": 512,
                 "brcmfmac43455-sdio.txt": 64}
        for n, sz in sizes.items():
            put(os.path.join(brcm, n), b"W" * (0 if empty_wifi_bin and n.endswith(".bin") else sz))
    if have_bt:
        put(os.path.join(vd, "firmware",
            "BCM4345C0_003.001.025.0172.0000_Murata_1MW_Arrow.hcd"), b"BT")
    mod._with_vendor_mount = lambda fn: fn(vd)
    return vd


def stage_amp(amp_dir, tweet=b"T" * 3262, woof=b"W" * 3262, unavailable=False,
              tamper=False, profile=TRUST_PROFILE, fingerprint=TRUST_FP,
              names=None, extra_role=False):
    """Mimic the host extractor's published layout: current -> gen-*/ with the trust-
    anchor identity (profile sha256 + consumer fingerprint) the firstboot validates."""
    if unavailable:
        with open(os.path.join(amp_dir, "audio-unavailable.json"), "w") as f:
            json.dump({"status": "audio-unavailable"}, f)
        return
    names = names or {"tweeters": "tas5805m_dsp_tweeters.bin",
                      "woofers": "tas5805m_dsp_woofers.bin"}
    gen = os.path.join(amp_dir, "gen-test")
    os.makedirs(gen, exist_ok=True)
    roles = {}
    for role, data in (("tweeters", tweet), ("woofers", woof)):
        fname = names[role]
        # a path-traversal firmware_name is written by basename so the file exists,
        # but the manifest advertises the hostile path.
        with open(os.path.join(gen, os.path.basename(fname)), "wb") as f:
            f.write(data)
        sha = hashlib.sha256(data).hexdigest()
        if tamper and role == "tweeters":
            sha = "0" * 64  # manifest disagrees with bytes -> must be rejected
        roles[role] = {"firmware_name": fname, "replay_bytes": len(data), "sha256": sha}
    if extra_role:
        roles["subwoofer"] = {"firmware_name": "tas5805m_dsp_sub.bin",
                              "replay_bytes": 3262, "sha256": "0" * 64}
    man = {"identity": {"profile_sha256": profile},
           "consumer_proof": {"function_fingerprint_sha256": fingerprint},
           "roles": roles}
    with open(os.path.join(gen, "amp-manifest.json"), "w") as f:
        json.dump(man, f)
    link = os.path.join(amp_dir, "current")
    if os.path.islink(link):
        os.unlink(link)
    os.symlink("gen-test", link)


class CriticalPhase(unittest.TestCase):
    def setUp(self):
        self.base, self.d, self.env = make_env()
        self.mod = load_module(self.env)
        self.proc = FakeProc()
        # enforce OpenSSH's privsep precondition: `sshd -t` fails unless firstboot has
        # created /run/sshd first (the clean-boot ordering gap codex/codex-mirror-2 found)
        self.proc.privsep_dir = self.env["MIRROR_RUN_SSHD"]
        original_run = self.mod.subprocess.run
        self.addCleanup(setattr, self.mod.subprocess, 'run', original_run)
        self.mod.subprocess.run = self.proc
        fake_vendor(self.mod)
        write_config(self.d["boot"])

    def done(self):
        return os.path.exists(os.path.join(self.d["state"], "critical.done"))

    def config_present(self):
        return os.path.exists(os.path.join(self.d["boot"], "mirror-firstboot.txt")) or \
            os.path.exists(os.path.join(self.d["boot"], "mirror-config.txt"))

    def test_happy_path_commits_wipes_and_reboots_once(self):
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertTrue(self.done())
        # Wi-Fi firmware + NVRAM alias installed
        fw = self.d["firmware"]
        self.assertTrue(os.path.exists(os.path.join(fw, "brcm/brcmfmac43455-sdio.bin")))
        self.assertTrue(os.path.exists(os.path.join(
            fw, "brcm/brcmfmac43455-sdio.lululemon,mirror-v1.1.txt")))
        self.assertFalse(self.config_present())    # secret wiped
        self.assertEqual(self.proc.reboots, 1)
        # provisioning boot id recorded
        prov = os.path.join(self.d["state"], "provisioned.bootid")
        self.assertTrue(os.path.exists(prov))
        self.assertEqual(open(prov).read().strip(),
                         "11111111-1111-1111-1111-111111111111")

    def test_location_written_for_conditions_and_absent_when_unset(self):
        loc = os.path.join(self.d["etc"], "lumenos/location.conf")
        self.mod.critical_dispatch()
        self.assertFalse(os.path.exists(loc))      # no location set: nothing written
        self.assertTrue(self.done())

    def test_location_file_matches_conditions_keys(self):
        write_config(self.d["boot"], LOCATION_NAME="Placida", LOCATION_LAT="26.83229",
                     LOCATION_LON="-82.26482", TIDE_STATION="8725667")
        self.assertEqual(self.mod.critical_dispatch(), 0)
        loc = os.path.join(self.d["etc"], "lumenos/location.conf")
        body = open(loc).read()
        self.assertIn("LAT=26.83229\nLON=-82.26482\nLOC_NAME=Placida\nTIDE_STATION=8725667\n", body)
        self.assertEqual(os.stat(loc).st_mode & 0o777, 0o644)

    def test_bad_location_never_blocks_provisioning(self):
        write_config(self.d["boot"], LOCATION_LAT="26.8", LOCATION_LON="", TIDE_STATION="x; rm")
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertTrue(self.done())
        self.assertFalse(os.path.exists(os.path.join(self.d["etc"], "lumenos/location.conf")))

    def test_location_write_error_never_blocks_provisioning(self):
        write_config(self.d["boot"], LOCATION_LAT="26.83229", LOCATION_LON="-82.26482",
                     TIDE_STATION="8725667")
        real = self.mod.atomic_write

        def failing(path, data, mode=0o644):
            if path.endswith("lumenos/location.conf"):
                raise OSError(28, "No space left on device")
            return real(path, data, mode)
        self.mod.atomic_write = failing
        self.addCleanup(setattr, self.mod, "atomic_write", real)
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertTrue(self.done())
        self.assertFalse(self.config_present())     # secrets still wiped
        self.assertFalse(os.path.exists(os.path.join(self.d["etc"], "lumenos/location.conf")))

    def test_location_text_rules(self):
        t = self.mod.location_text
        self.assertIsNone(t({}))
        self.assertEqual(t({"TIDE_STATION": "TWC0405"}),
                         "# Weather/tide location from the installer (mirror-firstboot).\nTIDE_STATION=TWC0405\n")
        for bad in ({"LOCATION_LAT": "91", "LOCATION_LON": "0"}, {"LOCATION_LAT": "1e1", "LOCATION_LON": "0"},
                    {"LOCATION_LAT": "1", "LOCATION_LON": "1", "LOCATION_NAME": "Home #2"},
                    {"TIDE_STATION": "abc"}):
            with self.assertRaises(ValueError):
                t(bad)

    def test_no_second_reboot_on_later_boot(self):
        self.mod.critical_dispatch()
        self.assertEqual(self.proc.reboots, 1)
        # second boot: new boot id, done, config gone -> no re-provision, no reboot
        set_boot_id(self.d, "22222222-2222-2222-2222-222222222222")
        chpass_before = sum(1 for c in self.proc.calls if c[0] == "chpasswd")
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertEqual(self.proc.reboots, 1)
        chpass_after = sum(1 for c in self.proc.calls if c[0] == "chpasswd")
        self.assertEqual(chpass_after, chpass_before)  # no re-provisioning

    def test_lost_reboot_marker_does_not_loop_across_boots(self):
        # critical done + provisioning boot id recorded, but reboot.requested marker was
        # lost (crash after queue). A LATER boot has a different boot id -> no re-request.
        self.mod.mark(os.path.join(self.d["state"], "critical.done"), "ok\n")
        self.mod.atomic_write(os.path.join(self.d["state"], "provisioned.bootid"),
                              "11111111-1111-1111-1111-111111111111\n")
        set_boot_id(self.d, "99999999-9999-9999-9999-999999999999")  # a boot already happened
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertEqual(self.proc.reboots, 0)   # boot-id guard prevents the loop

    def test_reboot_command_failure_does_not_loop(self):
        self.proc.reboot_fail = True
        self.assertEqual(self.mod.critical_dispatch(), 0)   # critical succeeded
        self.assertTrue(self.done())
        self.assertFalse(os.path.exists(
            os.path.join(self.d["state"], "reboot.requested")))
        # a later boot (new id) must not re-request despite the lost reboot
        self.proc.reboot_fail = False
        set_boot_id(self.d, "33333333-3333-3333-3333-333333333333")
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertEqual(self.proc.reboots, 0)

    def test_umount_failure_blocks_reboot(self):
        # G2: a failed/nonzero boot-media unmount must NOT be followed by a reboot
        # (never reboot over a still-mounted partition). Critical still succeeded.
        self.proc.fail.add("umount")
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertTrue(self.done())
        self.assertFalse(self.config_present())      # wipe happened before cleanup
        self.assertEqual(self.proc.reboots, 0)       # reboot withheld on dirty unmount

    def test_done_commits_with_sentinel_when_boot_id_unavailable(self):
        # G3: unreadable boot id -> DONE still commits (critical succeeded), but the
        # provisioned.bootid records an explicit sentinel and NO reprobe reboot is queued.
        os.remove(self.d["bootid"])
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertTrue(self.done())
        prov = os.path.join(self.d["state"], "provisioned.bootid")
        self.assertEqual(open(prov).read().strip(), "unavailable")
        self.assertEqual(self.proc.reboots, 0)

    def test_wifi_firmware_failure_is_critical_no_done_no_wipe(self):
        fake_vendor(self.mod, have_wifi=False)   # brcmfmac files absent -> raise
        self.assertEqual(self.mod.critical_dispatch(), 1)
        self.assertFalse(self.done())
        self.assertTrue(self.config_present())    # secrets preserved for retry
        self.assertEqual(self.proc.reboots, 0)

    def test_missing_config_fails_critical(self):
        os.remove(os.path.join(self.d["boot"], "mirror-config.txt"))
        self.assertEqual(self.mod.critical_dispatch(), 1)
        self.assertFalse(self.done())

    def test_empty_wifi_bin_is_rejected_no_done(self):
        fake_vendor(self.mod, empty_wifi_bin=True)   # 0-byte brcmfmac .bin
        self.assertEqual(self.mod.critical_dispatch(), 1)
        self.assertFalse(self.done())
        self.assertTrue(self.config_present())       # secrets preserved for retry

    def test_invalid_wifi_password_rejected_no_done(self):
        write_config(self.d["boot"], WIFI_PASSWORD="short")   # <8 chars, invalid WPA-PSK
        self.assertEqual(self.mod.critical_dispatch(), 1)
        self.assertFalse(self.done())
        self.assertTrue(self.config_present())

    def test_privsep_dir_created_before_sshd_t_on_clean_boot(self):
        # clean-boot ordering gap: /run/sshd does not exist yet; firstboot must create it
        # (root-owned, 0755) before `sshd -t`, else validation fails despite valid config.
        run_sshd = self.env["MIRROR_RUN_SSHD"]
        self.assertFalse(os.path.exists(run_sshd))      # nothing created it yet
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertTrue(self.done())                    # sshd -t passed -> critical done
        self.assertTrue(os.path.isdir(run_sshd))
        self.assertEqual(os.stat(run_sshd).st_mode & 0o777, 0o755)

    def test_sshd_validation_failure_is_critical(self):
        self.proc.fail.add("-t")   # sshd -t fails
        self.assertEqual(self.mod.critical_dispatch(), 1)
        self.assertFalse(self.done())
        self.assertTrue(self.config_present())

    SSHD = "ssh/sshd_config.d/20-mirror-firstboot.conf"

    def test_bad_ssh_key_keeps_password_login(self):
        write_config(self.d["boot"], SSH_KEY="not-a-real-key")
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertTrue(self.done())
        sshd = open(os.path.join(self.d["etc"], self.SSHD)).read()
        self.assertIn("PasswordAuthentication yes", sshd)
        self.assertNotIn("PasswordAuthentication no", sshd)

    def test_does_not_clobber_builder_permitrootlogin(self):
        # builder ships 10-mirror.conf with PermitRootLogin no; firstboot must not touch it
        builder = os.path.join(self.d["etc"], "ssh/sshd_config.d/10-mirror.conf")
        with open(builder, "w") as f:
            f.write("PermitRootLogin no\n")
        write_config(self.d["boot"], SSH_KEY=GOOD_KEY)
        self.mod.critical_dispatch()
        self.assertEqual(open(builder).read(), "PermitRootLogin no\n")
        mine = open(os.path.join(self.d["etc"], self.SSHD)).read()
        self.assertIn("PermitRootLogin no", mine)   # also re-asserted by firstboot

    def test_good_ssh_key_disables_password_and_is_deterministic(self):
        write_config(self.d["boot"], SSH_KEY=GOOD_KEY)
        self.mod.critical_dispatch()
        path = os.path.join(self.d["etc"], self.SSHD)
        body1 = open(path).read()
        self.assertIn("PasswordAuthentication no", body1)
        self.assertEqual(body1.count("PasswordAuthentication"), 1)
        # re-apply (idempotent): still exactly one directive, not appended
        self.mod.apply_config({"WIFI_SSID": "n", "PASSWORD": "p", "SSH_KEY": GOOD_KEY})
        body2 = open(path).read()
        self.assertEqual(body2.count("PasswordAuthentication"), 1)

    def test_chown_failure_keeps_password_login_not_locked_out(self):
        # a valid key whose ownership can't be applied must NOT disable password login
        self.proc.fail.add("chown")
        write_config(self.d["boot"], SSH_KEY=GOOD_KEY)
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertTrue(self.done())
        sshd = open(os.path.join(self.d["etc"], self.SSHD)).read()
        self.assertIn("PasswordAuthentication yes", sshd)
        self.assertNotIn("PasswordAuthentication no", sshd)

    def test_crash_after_done_before_wipe_resumes_wipe_without_reprovision(self):
        # simulate: DONE committed on a prior boot, but config still present (wipe
        # was interrupted). This boot must resume the wipe and NOT re-provision.
        self.mod.mark(os.path.join(self.d["state"], "critical.done"), "prior\n")
        # also pretend the one reboot already happened
        self.mod.mark(os.path.join(self.d["state"], "reboot.requested"))
        self.assertEqual(self.mod.critical_dispatch(), 0)
        self.assertFalse(self.config_present())           # wipe resumed
        self.assertEqual(sum(1 for c in self.proc.calls if c[0] == "chpasswd"), 0)
        self.assertEqual(self.proc.reboots, 0)            # no extra reboot

    def test_wipe_failure_preserves_done_for_recovery(self):
        # make os.remove on the config fail so wipe raises AFTER done is committed
        real_remove = os.remove
        cfg = os.path.join(self.d["boot"], "mirror-config.txt")

        def flaky_remove(p):
            if p == cfg:
                raise OSError("simulated wipe failure")
            return real_remove(p)
        self.mod.os.remove = flaky_remove
        self.assertEqual(self.mod.critical_dispatch(), 1)  # wipe failed -> status 1
        self.mod.os.remove = real_remove
        self.assertTrue(self.done())                       # but critical IS recorded
        self.assertTrue(self.config_present())             # retry will re-wipe


class OptionalPhase(unittest.TestCase):
    def setUp(self):
        self.base, self.d, self.env = make_env()
        self.mod = load_module(self.env)
        self.proc = FakeProc()
        original_run = self.mod.subprocess.run
        self.addCleanup(setattr, self.mod.subprocess, 'run', original_run)
        self.mod.subprocess.run = self.proc
        fake_vendor(self.mod)
        # pretend critical already succeeded
        self.mod.mark(os.path.join(self.d["state"], "critical.done"), "ok\n")

    def opt_status(self, step):
        p = os.path.join(self.d["state"], "optional", step)
        return open(p).read() if os.path.exists(p) else None

    def amp_installed(self):
        return os.path.exists(os.path.join(
            self.d["firmware"], "tas5805m_dsp_tweeters.bin"))

    def test_all_optional_succeed(self):
        self.assertEqual(self.mod.optional_dispatch(), 0)
        self.assertTrue(self.opt_status("bt").startswith("done"))
        self.assertTrue(self.opt_status("amp").startswith("deferred"))  # not installed here
        self.assertTrue(self.opt_status("resize").startswith("done"))
        self.assertFalse(self.amp_installed())
        self.assertEqual(self.proc.reboots, 0)

    def test_optional_skipped_when_critical_not_done(self):
        os.remove(os.path.join(self.d["state"], "critical.done"))
        self.mod.optional_dispatch()
        self.assertIsNone(self.opt_status("amp"))

    def test_amp_is_deferred_and_never_installs_at_runtime(self):
        # even with a fully valid-looking staged generation, firstboot does NOT install
        # amp at runtime (provenance/atomicity handled by host image composition instead)
        stage_amp(self.d["amp"])
        self.mod.optional_dispatch()
        self.assertTrue(self.opt_status("amp").startswith("deferred"))
        self.assertFalse(self.amp_installed())

    def test_resize_is_skipped_on_a_read_only_slot_root(self):
        self.proc.root_fstype = "squashfs"     # A/B layout ab-1
        fake_vendor(self.mod, have_bt=True)
        self.mod.optional_dispatch()
        self.assertEqual(self.opt_status("resize").strip(), "done: not needed: read-only slot root")
        self.assertFalse(any(c and c[0] == "resize2fs" for c in self.proc.calls))

    def test_optional_failures_do_not_touch_critical_or_reboot(self):
        self.proc.fail.add("resize2fs")
        fake_vendor(self.mod, have_bt=False)  # BT missing
        self.assertEqual(self.mod.optional_dispatch(), 0)
        self.assertTrue(self.opt_status("bt").startswith("degraded"))
        self.assertTrue(self.opt_status("amp").startswith("deferred"))
        self.assertTrue(self.opt_status("resize").startswith("degraded"))
        # critical DONE untouched; no reboot
        self.assertTrue(os.path.exists(os.path.join(self.d["state"], "critical.done")))
        self.assertEqual(self.proc.reboots, 0)

    def test_optional_resize_hang_is_bounded_and_degrades(self):
        self.proc.hang.add("resize2fs")
        self.assertEqual(self.mod.optional_dispatch(), 0)
        self.assertTrue(self.opt_status("resize").startswith("degraded"))
        self.assertTrue(self.opt_status("bt").startswith("done"))   # others still ran

    def test_one_step_exception_does_not_abort_the_others(self):
        # F6: even if a step raises past its own handler (e.g. status-I/O failure),
        # the dispatcher isolates it so later steps (resize can relieve space) still run.
        def boom():
            raise RuntimeError("status-io failure")
        self.mod.optional_bt = boom
        self.assertEqual(self.mod.optional_dispatch(), 0)
        self.assertTrue(self.opt_status("resize").startswith("done"))
        self.assertTrue(self.opt_status("amp").startswith("deferred"))

    def test_state_dir_creation_failure_still_runs_resize(self):
        # G1: if OPT_DIR cannot be created (ENOSPC/read-only), the dispatcher must NOT
        # bail — steps run best-effort and resize2fs (which can relieve space) is attempted
        # even though its status can't be persisted.
        real_makedirs = os.makedirs
        optdir = os.path.join(self.d["state"], "optional")

        def flaky(path, *a, **k):
            if os.path.abspath(path) == os.path.abspath(optdir):
                raise OSError("ENOSPC: cannot create optional state dir")
            return real_makedirs(path, *a, **k)
        self.mod.os.makedirs = flaky
        try:
            self.assertEqual(self.mod.optional_dispatch(), 0)
        finally:
            self.mod.os.makedirs = real_makedirs
        self.assertTrue(any(c and c[0] == "resize2fs" for c in self.proc.calls))

    def test_optional_idempotent_skips_done_steps(self):
        stage_amp(self.d["amp"])
        self.mod.optional_dispatch()
        before = len(self.proc.calls)
        self.mod.optional_dispatch()   # second boot: all done -> skip work
        # resize2fs should not be invoked again
        after_resize = [c for c in self.proc.calls[before:] if c and c[0] == "resize2fs"]
        self.assertEqual(after_resize, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
