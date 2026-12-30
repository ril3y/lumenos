# QEMU owner-unit harness

`tests/qemu-owner-units.py` boots a real A/B slot image (kernel, initrd, root.img) under
`qemu-system-aarch64 -M virt` with systemd. Then it drives the owner-page update path
through the image's own units and sandbox settings. It exists because unit tests run as an
unrestricted user, so they cannot catch a systemd restriction that silently blocks the
updater: an empty CapabilityBoundingSet, ProtectSystem=strict without the needed
ReadWritePaths, or PrivateDevices.

## Invocation

```
python3 -I tests/qemu-owner-units.py --image IMAGE_DIR --work WORK_DIR [--no-network]
```

- `IMAGE_DIR` must contain `Image`, `initrd`, `root.img`, `imx8mm-mirror.dtb` and
  `slot.json`, either a `build-slot.py` output or a candidate's `ab-slot/`. Each file's
  hash must match `slot.json`.
- `WORK_DIR` must be new or empty. It holds about 4 GB of sparse images, the serial logs,
  `results/<phase>/` evidence and `report.json`.
- `--dev-image DIR` sets the slot the developer channel offers. The default is `--image`,
  so the trial boot runs the same code under a newer developer version label.
- `--no-network` skips the steps that check the real stable channel (reported as SKIP).
  The developer server on the host stays reachable at 10.0.2.2.
- `--remote USER@HOST:lumenos-qemu-harness` boots under HVF on an arm64 macOS host
  (`qemu-system-aarch64 -accel hvf -cpu host`, Homebrew QEMU; tested on a Mac mini M4).
  Disks, fixtures and the throwaway PKI are still prepared on this host. `disk.img`,
  `results.img`, the kernel/initrd, the served developer channel and the throwaway server
  certificate are rsynced to `~/lumenos-qemu-harness/<work name>/` on the remote host.
  `remote/remote-run.py` serves the channel on the remote's 127.0.0.1, which the guest
  reaches as 10.0.2.2, and runs the boot. boot.scr emulation and the control-block reads
  stay here, done with `dd` over ssh. The results disk and serial logs are copied back
  after each boot. `report.json` records the remote host facts, accel, QEMU version and
  ship/boot times. Remove everything with `rm -rf ~/lumenos-qemu-harness`. Under HVF the
  held-updater status call takes 0.2–0.7 s, so owner-mode job requests reach the units and
  the `unit-direct` fallback never triggers. An M4 is much faster than the Mirror's A53,
  so HVF timing proves nothing about the Mirror's deadlines.
- `--case refused-reboot` runtime-masks `reboot.target` and `systemd-reboot.service`
  before the owner os-install. It passes when the trial is armed and the OS status does
  not claim `rebooting`.
- `--case immutable-leftover` sets EXT2_IMMUTABLE_FL (debugfs, no root needed) on
  `slots/b/var/upper/lib/mirror-cache/session.db`. It passes when the owner os-install
  fails with a truthful error, no trial is armed and active stays a.
- Both cases need an image whose developer install gets as far as slot cleanup or
  staging. On 0.7.0 they stop at signature verification.
- `--phase probe` runs one boot that only records the environment and the TCG timing
  diagnostic.
- `--phase trial-selftest` is a self-test of the harness's trial half. It is never an
  owner-unit result. The host pre-stages slot b with the developer slot, its channel and
  signature, and arms a trial (active=a, trial=b, 3 tries). The harness then checks the
  boot.scr emulation, the trial boot and the boot-ok commit.

The run needs no root, no production key, no Mirror and no packages beyond what zeus
already has: qemu-system-aarch64, fakeroot, unsquashfs, e2fsprogs, ssh-keygen and openssl.
TCG is slow, so expect several minutes per boot plus the 550 MB slot download in the guest.

## What runs where

Host:
1. Pins the image hashes. Extracts `lumenos-abctl` and `update.conf` from the image under test.
2. Generates a throwaway developer ed25519 key and a private CA. The CA comes from
   `scripts/dev/serve-dev-channel.py init-pki --host 10.0.2.2`.
3. Signs an OS developer channel (`lumenos-os-update-dev`) for `developer_version`, then
   serves it over HTTPS on 127.0.0.1, which the guest reaches as 10.0.2.2. A small static
   server is used because `serve-dev-channel.py` only has `/ui/` routes.
4. Builds the userdata ext4 without root (`fakeroot` + `mkfs.ext4 -d`):
   - slot a holds the real image.
   - slot b is a previously booted slot: old placeholder files plus a
     `slots/b/var/{upper,work}` layer with entries owned by uid 1000, 988 and 998 and by
     root. It includes 0700 and 0500 directories that root does not own, a sticky 1777
     `tmp` holding other users' entries, and an overlay whiteout.
   - The guest fixtures go into the shared `/etc` overlay upper.
5. Writes a control block with active=a and no trial.
6. Emulates `boot.scr` with the image's own `abctl.plan_boot()` before each boot.
7. After each poweroff, reads the control block from the host side and pulls the
   evidence off the results disk with `debugfs rdump`.

Guest (`guest/owner-driver.py`, run by `qemu-owner-test.service` after `lumenos-boot-ok`):
- Every owner request goes through the image's own owner client
  (`updates_routes.Client`). It is sent from a child process that has dropped to the
  `lumenos-control` user, so `update-helper.py` sees real SO_PEERCRED.
- The driver never runs an updater and never changes a unit or its settings. As root it
  only reads evidence: `systemctl show`, the journal, state/status files and
  `lumenos-abctl status`.

Install phase (boot 1, slot a):
1. owner status
2. settings GET
3. settings-automatic save
4. ui-check against the real stable channel (network)
5. os-check against the real stable channel (network)
6. settings-developer save, with a private-CA endpoint for OS only
7. settings GET to confirm the developer settings took effect
8. developer os-check, then confirm the replay floor persisted
9. confirm the OS update offer
10. os-install through `lumenos-control-os-install.service`

Cross-slot developer replay-floor gate: this runs in the trial boot on slot b, after
boot-ok commits.
- `replay-floor-carried-to-slot-b`: the floor file accepted on slot a (copied to
  `results/install/floor-slot-a.json`) is byte-identical on slot b. It holds exactly one
  row for the base channel's revision, sha256 and version.
- `replay-lower-refused`: the fixture server switches to a channel signed at a LOWER
  revision. The owner developer os-check must fail with `revision went backwards`. There
  must be no offer, and the floor bytes must stay unchanged.
- `replay-equal-different-refused`: the server switches to a channel at the EQUAL
  revision with different signed bytes (changed notes). The check must fail with
  `equal developer revision has different bytes`, with no offer and the floor unchanged.
- How the variants work: all of them are signed with the same throwaway key and live
  under `served/os/variants/`. The configured URL `/os/channel.json` serves the variant
  named in `os/current-variant`. The guest driver switches it with the test-only
  `GET /harness/select/<name>` on the same private-CA origin, and restores `base` at the
  end. The base channel is at revision 2.
- The developer version is the image's version core with patch+1, so it always sorts
  newer than the image under test.

Trial phase (boot 2): this boot happens only if the install armed a trial. The host
emulates boot.scr, which counts one try and boots slot b. The phase then checks that
boot-ok committed: active=b, no trial, owner OS state `committed`, installed version equal
to the developer version.

## TCG timing and the `unit-direct` fallback

The owner helper allows a fixed 5 s for each held-updater `status` call
(`updates_policy.Backend.execute`). The updaters run with `-X pycache_prefix=/dev/null`, so
every call recompiles all the stdlib modules it imports. On zeus under TCG that costs
about 7.8 s, against 1.8 s with the stdlib bytecode
(`results/*/steps.jsonl` → `diagnostic-tcg-speed`). The owner `status` request therefore
fails with `update_command_unavailable` under TCG. Every job request then fails too,
because dispatch reads status first. This is a QEMU speed limit, not proof that the
Mirror misses the deadline. The same per-call recompile does run on the Mirror, though,
so measure its margin there.

When an owner job request is refused with `update_command_unavailable` or
`update_status_unavailable`, the driver writes the owner-mode record as a FAIL and then
adds a second record, `<step>-unit-direct` (mode `unit-direct`):
- It queues the job with the image's own `updates_policy` Store.
- It starts the same unit through the image's `Backend.start`, as the helper would after
  admission.
- The unit, worker, updater, settings and sandbox are not changed. Only the helper's
  admission view is skipped.

These records carry the real unit Result, ExecMainStatus and sandbox evidence. They are
not owner-path passes. A native arm64 host (KVM/HVF) is needed for owner-mode job
verdicts.

After a failed settings request, the owner reply only carries a code. The step adds a
`diagnostic` block: the same updater settings call, rerun under the `[Service]` sandbox
lines copied verbatim from the installed `lumenos-control-updates@.service`
(`systemd-run -p ...`). It records the traceback and is never counted as a result.

## Evidence

Each step in `results/<phase>/steps.jsonl` records:
- the owner request and reply, including the peer uid/gid the driver ran as
- for job steps, the job and its polled phases, plus `systemctl show` for the job unit:
  Result, ExecMainStatus, CapabilityBoundingSet, ProtectSystem, ReadWritePaths,
  PrivateDevices, DeviceAllow, MemoryPeak and others
- that invocation's journal
- for settings steps, the effective settings-helper template properties
- the durable state files before and after the step (`update.conf`, `developer.json`,
  floors, updater state and status, `job.json`, the layout receipt)
- the boot ID and the control block
- for failures, the updater's unredacted `last_error`

`environment.json` records the image file hashes, the unit files as installed, failed
units, the health units, the network, mounts and the slot b tree. `report.json` adds the
source head and harness file hashes, image pins, the developer channel digests, every
guest fixture, the qemu argv and timing, and the host-side control block before and after
every boot.

## Substitutions (also in fixture.json `guest_fixtures`)

- Health units: QEMU virt has no GC520, display, panel or camera, so
  `lumenos-compositor` and `lumenos-kiosk` can never become active. The guest's
  `/etc/lumenos/update.conf` keeps the image's own content, and the harness appends
  `OS_HEALTH_UNITS` and `OS_HEALTH_WAIT` to it. A virtual pass does not qualify the
  Mirror's GPU, display, camera or board bootloader.
- Boot loader: there is no U-Boot. The host applies `plan_boot()`, which is the model
  the real boot.scr is tested against (`test_ab_uboot_sandbox.py`).
- Storage: virtio disks instead of eMMC.
- Kernel command line: `lumenos.qemutest` and `lumenos.qemuresults` are added.
- Stable trust: nothing is substituted. The image's production `allowed_signers` checks
  the real published channels, and the production key is never available here.
