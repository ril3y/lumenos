# Source kernel build

`scripts/build-kernel.sh` builds Linux, the board DTB and matching in-tree and
external modules from locked source archives. It never writes a Mirror device.
The full known `kernel/kernel.config` is the baseline; a small required fragment
and selected memory profile are merged before `olddefconfig` in a fresh output
directory. The resulting config is asserted again, and its changes are recorded.

```sh
ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- scripts/build-kernel.sh \
  --work build/out/kernel --profile mirror-cma256
```

The work directory must be fresh. Archives are cached in ignored `build/cache`;
`--offline` requires both verified archives already present. `--prepare-only`
checks the source/patch/config contract without compiling. `--dt-only` additionally
configures and compiles/checks the DTB. No prebuilt fallback occurs on failure.
Install compiler/build prerequisites separately; the script does not run apt.
The first source toolchain contract is GCC14.2.0, binutils2.44, target
aarch64-linux-gnu. This differs from the legacy GCC13.3 binaries and requires
new qualification; it does not promise binary equality or hot-swap compatibility.

## Inputs and outputs

`build/locks/kernel-sources.json` pins archive hashes, source commits, patch order
and hashes of the canonical config/DTS, required fragments and external helper
sources. Source archive hashes were checked against downloaded bytes; the Linux
hash is listed in kernel.org's checksum publication. This is not a claim that
this work independently verified its PGP signature. References:
[stable Linux tag](https://kernel.googlesource.com/pub/scm/linux/kernel/git/stable/linux/+/refs/tags/v6.18.60),
[kernel archive checksums](https://cdn.kernel.org/pub/linux/kernel/v6.x/sha256sums.asc),
[v4l2loopback release](https://github.com/v4l2loopback/v4l2loopback/releases/tag/v0.13.2).

The nine locked patches must apply and produce a DTS exactly equal to
`kernel/imx8mm-mirror.dts` before the profile override is appended. Neither copy
silently overwrites the other. Patch0002's historical source-tree `.config` is
removed before the independent fresh O= configuration is generated.

The compiled output is `WORK/dist`: Image, DTB, config, kernelrelease, complete
modules tree/archive, kernel checks, config diff, build manifest, source license
texts and checksums. The v4l2loopback0.13.2 patch and `mirror_reset_now` are built
against that exact kernel/config; `mirror-buttond` is cross-compiled from source.
No old overlay `.ko` is a substitute for these outputs. The new kernelrelease is
`6.18.60-lumenos-cma256` (or `-cma128`); deploy Image/DTB/modules as one set.

The checker inspects active resolved DT components, reciprocal graph endpoints,
both GPU nodes, both Hantro blocks, both amp addresses, Wi-Fi/BT/camera nodes,
config symbols, AArch64 module ELF/vermagic and dependency closure. It does not
prove a camera, speaker, radio or video decoder works on hardware.

## Memory and display

Default `mirror-cma256` requests **256 MiB**, dynamically allocated as the
reusable default shared DMA pool. `mirror-cma128` retains the previous pool size
as a comparison profile. DT is the authority; no physical CMA address or new
`cma=` command line is introduced. The Kconfig fallback uses the same selected
size. The rpmsg reservation and all original no-map declarations are preserved;
bootloader-supplied OP-TEE reservations must still be checked at runtime.

The 256 MiB candidate budgets approximately 24 MiB triple XRGB scanout, 48 MiB
of sixteen distinct NV12 decoder surfaces, 24 MiB additional XRGB intermediates,
32 MiB camera buffers and headroom. Shared DMA-BUFs must not be double counted,
and not every GPU allocation uses CMA. More CMA does not repair a missing Mesa
NV12 import/conversion path. It reserves a larger movable pool, not proof that
128 MiB caused a stall. Validate effective CmaTotal/CmaFree, memory reservations
and concurrent workloads before graduating this candidate.

Weston owns application rotation (`rotate-90`). Existing console-only fbcon
rotation support remains available. Panel timing/left-edge clipping is pending
exact evidence: no porch, clock, crop or kernel content rotation is changed.
The Mesa NV12 work is a separate userspace track.

## Reproducibility and qualification

The builder controls timestamp, user/host/build number, source debug paths,
module archive order/owners/times and gzip timestamp. These follow the
[kernel reproducible-build guidance](https://docs.kernel.org/kbuild/reproducible-builds.html).
It records compiler/tool identities and artifact hashes. Complete environment
pinning and a successful two-clean-build comparison remain separate evidence;
one successful build is not a byte-reproducibility certificate.

Before deploying, validate the entire output set and preserve the known-good
legacy set. On the user-run unit test: effective 256 MiB pool with no conflicting
cmdline override, OP-TEE/rpmsg exclusions, matching uname/module vermagic, live
etnaviv renderer gate, Hantro decode, Wi-Fi/SSH, both audio paths with this unit's
verified amp data, camera capture/loopback sharing, reboot and button behavior.
No build or CI success authorizes a flash or modifies the held install engine.
