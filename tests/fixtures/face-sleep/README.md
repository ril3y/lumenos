# Face sleep power feed, schema 1

These exact bytes are shared between the control producer, root dim/shared UI policy and renderer. `MANIFEST.sha256` covers every JSON vector. Five valid and eighteen invalid shape/consistency vectors; consumers also test trusted-file ownership/path checks, current boot and monotonic freshness against their own runtime.

For fixture replay use boot `11111111-2222-4333-8444-555555555555` and monotonic 100000 ms. Freshness lifetime is exactly 3000 ms, never arrival-relative. `mono_ms` is kernel monotonic time, not browser performance.now(). A browser must rely on the same-boot trusted transport and subtract transport/sample age conservatively, never compare its different-origin performance clock numerically to kernel uptime. Repeated sequence must not extend an arrival deadline. Backwards sequence, same sequence with changed content, or a retired generation is invalid. A new process generation permits sequence reset.

An inactive schedule always passes through to existing dim policy. An active sleeping schedule requests off. An active motion wake requests full; why may be home/window when there is no motion page. Unknown or stale presence does not create/refresh motion; a bounded existing hold may finish. Current provisional presence also includes startup and ambient transitions, so this is activity, not person identification.

Missing/stale/invalid output is pass, not a command to remain dark or to brighten unconditionally. The renderer must not allow this decision to bypass protected indicators or to claim a hardware-write acknowledgement. Agent content, setup and preview do not acquire wake authority. See server/README.md, Face schedule and backlight, for precedence, publication and deployment prerequisites.
