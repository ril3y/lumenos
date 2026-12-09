# Required tools for GUI first-boot acceptance

The GUI checker depends on the exact packages in
`required-hardware-acceptance-packages.txt`. Reference `packages.txt` entries are
optional intersections with the locked snapshot; they cannot establish that a
mandatory diagnostic program will be installed. In particular, ethtool was not
in the old reference list and was omitted even when available.

The builder now requires all diagnostic packages before apt installation and
verifies installed arm64/all versions in
`image-hardware-acceptance-packages.json`. Offline staged-root validation checks
the actual executable AArch64 files for all 23 commands in
`hardware-acceptance-policy.py`; missing, nonexecutable, wrong-architecture or
conflicting aliases fail. These are file/metadata checks, not target execution.

The package receipt is bound into build-components, artifact-manifest and
checksums. Generic release packaging refuses missing/incomplete/wrong-architecture
or producer-mismatched receipts even if neighboring hashes are recomputed. The
required list and validator are included in the source bundle. A previous image
cannot acquire this contract by changing source metadata alone; rebuild it.

No package receipt proves that a driver, blob or hardware works. Per-unit
Wi-Fi/BT/DSP firmware still comes from the user's approved source during assembly
or provisioning and is never added to the generic image by this change. Qualified
runtime media, GC520 session authorization and the watched post-boot checks remain
separate requirements. No player activation, sudoers grant, hardware action,
proprietary bytes or private settings are added here.

The follow-up audit adds `mesa-utils`, `mesa-utils-bin`, `evtest` and
`wireless-regdb`, bringing the mandatory diagnostics to19 packages. EGL and event
tools match the hand-assembled inventory; regulatory.db and its signature must
actually be present in the staged root. Kernel config and the post-olddefconfig
required gate now both require `CONFIG_BT_LE=y`; an old BLE-disabled kernel is
rejected. This source fix still needs an actual kernel/image rebuild.

Three CC0 synthetic8-frame clips and their manifest/license are included under
`/usr/share/lumenos/acceptance/fixtures`. See the exact gap/probe/evidence matrix in
`HARDWARE-FIRSTBOOT-AUDIT.md`. The staged-root and generic bundle checks bind the
actual clips to source pins and reject a relabelled manifest, missing/duplicate
producer entries or changed bytes even after neighboring hashes are recomputed.
Source bundles include the generator and corpus; hardware qualification remains
open. A generic image's receipt cannot establish loaded DSP or Bluetooth patch
success.
