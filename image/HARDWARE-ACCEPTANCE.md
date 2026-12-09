# Required tools for GUI first-boot acceptance

The GUI checker depends on the exact packages in
`required-hardware-acceptance-packages.txt`. Reference `packages.txt` entries are
optional intersections with the locked snapshot; they cannot establish that a
mandatory diagnostic program will be installed. In particular, ethtool was not
in the old reference list and was omitted even when available.

The builder now requires all diagnostic packages before apt installation and
verifies installed arm64/all versions in
`image-hardware-acceptance-packages.json`. Offline staged-root validation checks
the actual executable AArch64 files for all 21 commands in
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
