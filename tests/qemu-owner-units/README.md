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

## Real previous-release policy upgrade gate (source draft; not yet executed)

Use `--upgrade-from PREVIOUS --image NEXT` for a **real, distinct prior release**.
Do not substitute NEXT's root, passwd, policy template, dispatcher, settings or
service files as the previous release. Run independently with the reviewed real
0.7.1 artifact and the reviewed real 0.7.2 artifact:

```
python3 -I tests/qemu-owner-units.py --upgrade-from PREVIOUS_071 --image NEXT_REVIEWED \
  --work NEW_071_WORK --no-network --remote USER@APPROVED_HOST:lumenos-qemu-harness
python3 -I tests/qemu-owner-units.py --upgrade-from PREVIOUS_072 --image NEXT_REVIEWED \
  --fallback-image PREVIOUS_071 --work NEW_072_WORK --no-network --remote USER@APPROVED_HOST:lumenos-qemu-harness
```

These are invocation examples, not authorization to run an image or remote host.
Source and image review is required first. The new case has four actual boots:

1. `seed`: boot PREVIOUS on slot a. Its actual image-owned
   `lumenos-update-policy.service` must execute successfully and produce the
   persistent root-owned 0755 dispatcher and exact root-owned 0644 timer drop-ins.
   The dispatcher must hash to PREVIOUS's own template. Record the actual unit
   invocation, source/target facts and `/etc` upper metadata inventory. The host
   never seeds dispatcher/drop-in bodies.
2. `install`: boot that same PREVIOUS again with the **same disk and produced
   `/etc`**. Check its policy again; request developer settings/check/install only
   through the image's owner client/helper/worker/actual units. Unit-direct
   fallback is forbidden. NEXT's original slot pins, rather than PREVIOUS's,
   describe the linked payload bytes. A pre-sign check binds every linked file
   to those next-image pins. The test channel changes only the metadata's version
   and tag to a valid next-core development label and signs it with throwaway
   developer trust. Root.img, Image, initrd and dtb remain the actual artifact
   bytes. This is not a production-release-key or stable-channel qualification.
3. `trial`: boot NEXT on b with the unchanged persistent `/etc`. Its policy job
   must accept and preserve the exact admitted PREVIOUS dispatcher SHA. The new
   template may differ. Boot-ok must actually execute this boot and commit the
   trial; a successful/stale status file or skipped dependency is insufficient.
   The existing privileged-tools and cross-slot replay checks still run on NEXT.
4. `rollback`: only after NEXT committed, the host administratively arms the
   unchanged old a as a counted trial. Boot real PREVIOUS again with the same
   persistent `/etc`. Its own strict old policy installer must succeed and its
   own boot-ok must actually judge/commit a. No dispatcher replacement is made
   by the host. This tests old-root policy/boot compatibility, **not** an owner
   downgrade or a physical forced-failure rollback.

The previous release's observed sudo mode is historical metadata in this case
(0.7.1 has the known stripped-setuid defect); it is never called a privileged-tools
PASS. NEXT's privileged-tools check is mandatory. Full firstboot provisioning is
also not a PASS: the image's firstboot really attempts to run, but QEMU lacks the
Mirror's vendor/MIRRORBOOT environment. Its failure/journal is recorded explicitly.
The gate qualifies actual policy production and retained-state upgrades, not Wi-Fi,
factory composition, the physical bootloader, sensors or GPU.

The live 0.7.2 case requires `--fallback-image PREVIOUS_071`. Initial slot b
contains the exact pinned 0.7.1 slot files and slot.json, not fabricated slot files.
Its additional multi-owner var layer remains a declared cleanup-stress fixture.
The real inactive fallback is recorded before the owner install overwrites b.
The existing mixed-baseline old071 refusal is not executed or called PASS.

The two successful histories must remain distinct:

| Actual producer | Persistent dispatcher | Next preserves | Old root used after return |
| --- | --- | --- | --- |
| real 0.7.1 | c6971a22… (0.7.1 source) | exact 0.7.1 body | same real 0.7.1 |
| real 0.7.2 | a2ec6afa… (0.7.2 source) | exact 0.7.2 body | same real 0.7.2 |

The already shipped mixed history **0.7.2/a2ec → old 0.7.1/c697** is an expected
strict old-root policy refusal. New source cannot retrofit that old root. It is
not included in, or relabelled as, a passing return-to-same-baseline result.

`--case policy-foreign` is a separate negative case with real upgrade inputs. A
recorded trial-only test unit appends an inert comment to the existing root-owned
persistent guard before the next policy job. It preserves normal owner/mode/link
geometry, so the unknown bytes themselves must be refused. The fixture runtime-
masks reboot solely to let the driver observe the verdict. Policy must fail,
boot-ok must nevertheless execute and judge the current trial unhealthy, and the
owner status must truthfully show failure/restart-needed. No old-root success is
claimed for deliberately foreign persistent bytes. This case runs seed/install/
trial only; the unknown-guard failure is not evidence of recoverable old-root
policy admission.

`tests/test_qemu_real_upgrade.py` only checks pure contracts and synthetic file
plans. It does not boot QEMU, create a filesystem image, generate a key, run a
unit, touch a host account or use a remote host. Until the reviewed real images
are run, all actual-unit results remain unqualified.

### Evidence required for a passing upgrade result

Every upgrade phase now fails closed unless QEMU exited 0 without timeout, the
driver did not crash, bounded JSON evidence is present and valid, summary is
non-empty, and all named critical phase rows are uniquely PASS. Seed, trial,
return-to-old and committed-negative boots require a valid phase/boot-bound
`done.json`. Missing or empty reports never count as completion, even if another
unit happened to commit the control block.

Install may legitimately reboot before `done.json`. That exception requires a
schema-2 marker containing the exact accepted owner job/reply and real control UID,
matching current boot IDs and a recent monotonic request, plus the previous-policy,
owner check/offer/settings PASS rows and active-a/trial-b/three-tries control state.
Marker filename presence alone is insufficient. Completed install additionally
requires its install row and final failed-unit check. Duplicate keys, nonfinite
JSON, truncated/oversized evidence, and direct-unit admission fail qualification.

`failed_unit_policy` in fixture.json is an exact phase/case allow-list. Known
virtual compositor, firstboot and SSH failures are emitted as **UNQUALIFIED** rows
with reasons. Every unexpected unit fails. Policy/boot-ok failures are never
virtual exceptions; only the stated foreign-policy cases accept them as expected
negative observations, with separate mandatory judgment/reason/hash assertions.
The final failed-unit check also covers failures after owner operations. Deliberate
replay-check failures have their own exact trial-only exception and remain subject
to their independent replay assertions.

`--case policy-foreign-committed` adds a fourth, already committed NEXT boot instead
of returning old a. Its explicit fixture poisons the guard but does **not** mask
reboot. Actual policy and boot-ok must execute/refuse, the live guard must equal
poison.after and originate from the pinned baseline, and the owner reply must say
why policy safeguards failed. At least ten observations over five seconds require
unchanged control blocks, no queued reboot/shutdown job, and loaded/unmasked reboot
units. Driver absence caused by an erroneous reboot is itself a qualification
failure. This is a bounded no-reboot observation, not a physical power test.

Return-to-old additionally requires the owner view to say `committed`; merely
showing the old installed version is insufficient. Both foreign cases require the
policy reason in the owner reply, not just a status file or an unexplained
`unavailable`, and require an actual poison record whose after hash is the live
guard's hash. Release versions, full dispatcher hashes, exact reference labels and
required fallback versions live in `upgrade_baselines` in fixture.json. An unknown
previous release is refused until that baseline is explicitly reviewed and added.

The `upgrade` report/seed row explicitly says the seed is a clean previous-release
/etc plus declared QEMU fixtures, **not** the live unit's hand-repaired upgrade
history; NEXT must preserve that baseline guard. Upgrade mode does not qualify a
fresh NEXT /etc. Run the original standalone `--image NEXT` mode separately and
inspect its actual policy/unit evidence; a legacy standalone exit code alone does
not clear this fresh-image gate. Stable owner-page hardware updates and physical
forced-failure rollback remain separate requirements.


### Offline verdict follow-ups

Every host mode now writes `report.qualification` and maps a refused verdict to
exit 1. Standalone full mode requires the install and trial evidence, fresh-root
policy service facts pinned to the extracted image template, real owner install
marker, completed trial, and PASS replay rows. A completed install requires its
final failed-unit check too; an install interrupted by a genuine armed-trial
reboot uses the same narrowly validated owner-job marker as upgrade mode.
Missing evidence is not a successful run. Standalone negative cases do not clear
this positive full-install gate; their refusal evidence remains in the report.
Probe and trial-selftest modes have a separately labelled diagnostic completion
verdict, not full upgrade qualification.

Healthy upgrade trials must PASS all three replay checks. SKIP cannot qualify a
required check. Trial foreign-policy status must have exact reason
`update_policy_failed` and state exactly `restart-needed` in the masked-reboot
trial; the committed
foreign-policy case requires state `failed`. Text mentioning policy or safeguards
is insufficient. Aggregate `qualification.errors` includes the phase prefix for
every refused phase. Offline tests call the actual host main with synthetic IO
to pin the final verdict/exit wiring; they do not execute QEMU or an image.

## Supplemental Allowed networks rehearsal

Run this separately from the ordinary upgrade and rollback matrix. For example, with
the reviewed 0.7.5 slot as PREVIOUS and the 0.7.6 candidate as NEXT, use a new work
directory and the same remote option as the ordinary upgrade.

```sh
python3 -I tests/qemu-owner-units.py --upgrade-from "$PREVIOUS" --image "$NEXT" \
  --networks-gate --work "$NEW_WORK" --remote "$REMOTE"
```

Only this extra run puts synthetic LAN and VPN settings in the guest's shared
/etc overlay before the previous slot boots. It masks the control and bootstrap
timers in that guest to avoid opening an HTTPS listener with a fake identity.
The fixture supplies no socket link, network unit, helper or replacement client.
The normal run must still pass with the regular timers.

After the trial commits, the driver checks that the socket is enabled and active.
A child running as lumenos-control checks the link and socket metadata, then uses
the image's networks_routes.dispatch against the actual socket-activated helper.
The helper must reject deleting the VPN peer's range and the LAN bind range, add
one address, refuse a stale revision, then remove that address. Both successful
edits must produce an exact backup. The original bytes must be restored. Look for
a passing networks-helper-after-upgrade row in the trial summary. A missing row,
skipped probe or mismatched hashes fails the selected gate.

This exercises the helper's systemd sandbox and persistent overlay. The child
uses the service UID, without the control process's own sandbox. It supplies a
synthetic peer. Browser authentication, VPN routing and live client eviction
require separate checks.

## Read-only checks on an installed Mirror

QEMU virt has no physical Mirror backlight. After installation, run the following
on the Mirror during stable full brightness and again during normal sleep. No
camera request or network edit is made. The commands inspect both services and
run the shipped reader inside control's mount namespace with its UID and GID.
They do not reproduce its seccomp filter or prove the physical screen is lit.

```sh
set -eu
systemctl is-active lumenos-dim.service lumenos-control.service lumenos-control-networks.socket
systemctl is-enabled lumenos-control-networks.socket
readlink -e /etc/systemd/system/sockets.target.wants/lumenos-control-networks.socket
stat -c '%n %U:%G %a %h' /run/lumenos /run/lumenos/backlight.json /run/lumenos-control-networks.sock
for panel in /sys/class/backlight/*; do
    printf '%s\n' "$panel"
    cat "$panel/bl_power" "$panel/brightness" "$panel/max_brightness"
done
pid=$(systemctl show -p MainPID --value lumenos-control.service)
test "$pid" -gt 1
sudo nsenter --target "$pid" --mount -- /usr/bin/setpriv \
  --reuid=lumenos-control --regid=lumenos-control --clear-groups --no-new-privs \
  /usr/bin/python3 -I -B - <<'PY'
import os, runpy, time
from pathlib import Path
reader = runpy.run_path('/usr/local/lib/lumenos-control/indicator.py')['PanelState']()
print('reader uid', os.geteuid())
boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
first = None
for _ in range(2):
    row = reader.read()
    if not row or row.get('boot_id') != boot:
        raise SystemExit('missing, unreadable or wrong-boot backlight record')
    age = int(time.monotonic() * 1000) - row['mono_ms']
    print('age_ms', age, 'accepted', reader(), row)
    if not 0 <= age <= 3000:
        raise SystemExit('stale backlight evidence')
    if first is not None:
        if first['generation'] != row['generation'] or first['seq'] >= row['seq']:
            raise SystemExit('dimmer restarted or evidence did not advance')
        break
    first = row
    time.sleep(2)
PY
test "$(systemctl show -p MainPID --value lumenos-control.service)" = "$pid"
```

Expect a root-owned 0755 directory, a root-owned single-link 0644 record and a
root:lumenos-control 0660 socket. At full light expect bl_power 0, a positive
brightness equal to the requested level, mode full and accepted True. In sleep
expect power down, zero brightness and accepted False. An absent or unreadable
power attribute cannot establish camera readiness. Repeat if the panel changed
during sampling. A supervised on-device check of the actual sign still requires
separate approval.
