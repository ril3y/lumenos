# Source-to-image build and CI

From a trusted fresh checkout with Docker, Bash and Python3:

```sh
make check
make kernel PROFILE=mirror-cma256
# Use a fresh build/out/system for each invocation.
make image PROFILE=mirror-cma256
```

`make image` builds the pinned builder container, source kernel/DTB/modules and
helpers, then the generic Debian rootfs and FAT boot image, then assembles the
generic installer resource bundle under `build/out/system/dist`. It does not
write a device, personalize GPT/settings, publish a release or enable the held
lemonshatter install engine. `make kernel` stops at the source-built kernel set;
do not reuse that same work directory for `make image` without selecting a new
work directory. For example:

```sh
bash scripts/build-in-container.sh image --work /workspace/build/out/image-run \
  --profile mirror-cma256
```

The image build uses privileged container mounts for its isolated chroot.
Kernel-only builds and offline checks do not need that privilege. On x86 hosts,
an existing working ARM64 binfmt/QEMU setup is a host prerequisite for rootfs
chroots; these scripts do not silently alter host-global binfmt registration.
Native ARM64 hosts do not need that setup. Kernel cross-compilation itself uses
`ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu-` on either supported host architecture.

## Source-built input contract

The lower-level root builder now requires the generated kernel set explicitly:

```sh
sudo bash image/build-image.sh image-build \
  --kernel-dist build/out/kernel/dist
```

There is no prebuilt kernel input: the kernel is always the source-built set. The root builder
derives kernelrelease from the source manifest, validates the set, installs its
module tree and replaces the legacy overlay reboot `.ko` and button helper with
the newly compiled versions. Firstboot networking/login and layout are unchanged.

The [kernel contract](source-kernel-build.md) documents the pinned sources,
external camera/reboot modules, 128/256 MiB profiles and qualification list.

## Locked userspace inputs

`build/locks/userspace.json` records:

- The Debian builder image by immutable OCI digest.
- Dated Debian/security snapshot URLs and the exact three InRelease hashes.
- The two exact glibc ARM64 NumPy/OpenCV wheel filenames, URLs and SHA256s for
  Debian's CPython3.13. NumPy satisfies OpenCV's only applicable dependency.
- The common source epoch used for deterministic metadata.

Snapshot Release signatures/index/package hashes remain apt/debootstrap checks;
the extra InRelease digests bind the selected public metadata. The container's
first CA bootstrap uses signed Debian metadata over HTTP from that same fixed
snapshot; subsequent input downloads use HTTPS. This is not a PGP source-tag
signature claim. Lock updates are explicit source changes.

The wheel preparation downloads data but does not execute wheels on the host.
The rootfs installs with `--no-index --only-binary=:all: --require-hashes` from
the local locked wheelhouse and then runs `pip check`. No live PyPI dependency
resolution or source-package build is used. Full installed target and builder
package inventories are retained, along with kernel/component/artifact hashes.
Mandatory GPU packages still fail on exact missing names; no GPU probe runs in
the chroot. Unit-derived firmware/credentials are excluded from the generic set.

## Artifacts and provenance

The [on-mirror UI](ui-image-integration.md) is a separate pinned binary-release
input, not another source checkout compiled by this image builder. Its current
lock is explicitly unreleased, so the generic bundle records UI unavailable
while including Qt prerequisites. No scaffold is represented as a running face.

`dist` contains `kernel/`, `image/`, public extraction/install tools, explicit
locked source inputs/licenses, `release-manifest.json` and `SHA256SUMS`.
The packager validates the kernel's declared artifacts, the image release and
Image/DTB identities, and image artifact hashes before assembly. It copies only
allowlisted public tools/source, not arbitrary operator directories or stock
signed SDP boot components. The base boot image retains bounded personalization
slots: a real unit still needs its live GPT PARTUUID and private settings.
Firmware extraction and filesystem injection have their separate private local
receipts; they do not become distributable generic build inputs.

These are integrity/provenance records, not independent release signatures.
No release is automatically uploaded or signed by these scripts. GUI consumption
and native device command registration remain behind the existing HOLD.

## CI and reproducibility evidence

`.github/workflows/checks.yml` runs offline fixtures for pushes and PRs with
read-only repository permissions. `.github/workflows/image.yml` is manual-only:
it builds the whole image/resource bundle and retains artifacts, with an optional
two-clean-build comparison. Actions are pinned to immutable revisions. No
`pull_request_target`, board access, production secrets or release write token
is required.

The image job requires a **native ARM64 runner with at least 60 GiB free** and
sufficient kernel-build time; its runner label is an explicit dispatch input.
The default `ubuntu-24.04-arm` is available for public repositories, but standard
hosted storage is only guaranteed at 14 GB and may fail this preflight. Configure
a larger ARM64 runner or an isolated trusted ephemeral runner label rather than
assuming a small hosted runner can hold this broad kernel configuration. See
[GitHub runner specifications](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).
No runner was provisioned and no workflow was dispatched by this implementation.

```sh
make reproducibility PROFILE=mirror-cma256
```

This runs two fresh full builds in the same selected builder architecture,
discards first-pass intermediate trees after preserving the complete bundle,
and hashes every bundle regular file. Empty bundles/symlinks refuse comparison;
any missing, additional or changed file fails and gets a difference report.
Only a passing report is byte-reproducibility evidence. The implementation
controls kernel build identity/debug paths and module archive metadata; fixes
generic filesystem UUID/hash seeds, lazy initialization and creation time;
normalizes generated account dates, rootfs mtimes and FAT root-entry dates.
Remaining nondeterminism must be diagnosed from an actual two-build difference,
not hidden by dropping a mismatching file from the comparison.

The full privileged rootfs/container build and two-clean-build comparison are
not yet qualified by this code change. A fresh Linux6.18.60 source build completed
for `6.18.60-lumenos-cma256`: Image, DTB, in-tree modules, both external modules
and button helper all compiled, and the config/DT/module contract passed.
The source DTB's resolved graph/CMA contract and small regular-file ext4/FAT
determinism fixtures also passed; offline tests pass. The future CI run and
on-device boot remain distinct validation stages. Existing hardware Weston-gate qualification used the older
kernel and does not qualify this new source-built kernel/CMA candidate.
