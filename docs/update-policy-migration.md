# Persistent scheduled-update policy across A/B upgrades

The runtime dispatcher copied to `/etc/lumenos/update-dispatch` is a compatibility
ABI for older roots. The fresh-install image template is frozen byte-for-byte to
the reviewed 0.7.1 body (SHA256
`c6971a22e644d8b4ceec0d2f4cd203b1734fc1364e27ed07128f95ed282aa775`).
The reviewed 0.7.2 body (`a2ec6afa514ab76fd0a0b309ee8446684beb7273c2146c29b6f623aacfb58922`)
is also admitted. Their only difference is the timer child's Python bytecode-cache
flags. The 0.7.1 timer path retains that startup cost for compatibility; current
owner checks, installs and policy verification use the fast image-owned launchers.

The separate `/usr/share/lumenos/update/update-policy` helper installs and verifies
policy. It accepts only those exact dispatcher bytes, safe ownership/mode/link/name
metadata, and the fixed UI/OS ExecStart drop-ins. It preserves an existing admitted
body and atomically copies up the same bytes; it never replaces 0.7.2's body with
0.7.1's fresh default. An absent dispatcher gets the frozen default. Unknown bodies
or drop-ins are refused, with no consent changes or execution of their contents.
The boot unit and owner updater's ensure-policy boundary invoke this helper,
never the frozen runtime's legacy installer.

This supports two distinct tested trajectories: 0.7.1 → new image → 0.7.1 keeps the
0.7.1 baseline, and 0.7.2 → new image → 0.7.2 keeps the 0.7.2 baseline. The real old
installer runs again in the host regression against the unchanged persistent `/etc`.
An already-shipped 0.7.2 rewrite followed by an unpatched 0.7.1 root remains a known
legacy failure: new source cannot change that old strict installer. U-Boot fallback
is independent; no automatic conversion of foreign bytes is introduced.

Boot judgment uses `Wants` and `After` for policy, so a failed policy job cannot
silently skip boot-ok. Scheduled UI and OS units retain `Requires`. Every pending
trial requires both successful policy-service startup and a fresh image-helper
`--verify`, even when `OS_HEALTH_UNITS` is overridden. A failure takes the normal
unhealthy/reboot-or-reboot-refused path and never commits the trial. A committed or
fallback boot records its verdict and any policy failure without a reboot loop.
It withholds layout admission; the existing failed/unhealthy status tuple also
withdraws an older receipt from the same boot. Repair plus a successful fresh
verification clears that health refusal. The owner page shows the failure rather
than continuing to say the boot is being confirmed.

Host regressions use exact pinned old templates, private synthetic files and fake
systemd. Real previous-image owner-path upgrades and rollbacks on the same persistent
`/etc`, actual-unit credentials, and hardware qualification remain separate gates.

Outside a trial the health check is deliberately one-shot. A transient lock or
service failure pauses further updates; after repairing the cause, the device
administrator must restart lumenos-boot-ok.service or reboot to obtain a fresh
judgment. No automatic reboot is requested on an already committed/fallback boot.

The same-origin trajectories above do not imply cross-baseline compatibility:
c697 persistent state into an unpatched 0.7.2 root, or a2ec state into an unpatched
0.7.0/0.7.1 root, is rejected by that old root. Release notes must retain this known
limit. A policy fault is a separate boot-bound status facet; it never erases a
recorded rolled_back/trial-failed outcome.

The optional `policy_fault` status facet carries its own boot identity and is
validated separately from operation history. Older documents without it remain
accepted; an old-boot fault never pauses this boot. Old control software cannot
parse this new optional facet until its own old updater/boot check rewrites the
status using its known fields; this transient status limitation does not alter
control-block rollback or the preserved dispatcher baseline. Owner copy does not
claim that no OS update occurred merely because safeguard verification failed.
