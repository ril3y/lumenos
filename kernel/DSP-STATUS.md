# TAS5805M observed programming status

Patch0009 extends the exact eight-patch6.18.60 driver from the supplied offline
slice (public baseline SHA784f5d34…). It changes no gain cap, SAI format or
authenticated per-unit firmware byte format. It is a proposed source change;
no module is loaded and no board audio or power state is qualified by this work.

The read-only `lumenos_dsp_status` sysfs attribute emits the checker schema:
schema1, state, actual requested firmware name, SHA256 of the private retained
programming payload, length, positive programming generation and write_error.
The two expected per-unit filenames can report programmed; fallback/default
programs report unqualified. Filename components are bounded/safe before request.
The library SHA256 dependency is selected in Kconfig and required by the profile.
This reports kernel-observed I2C completion, not a DSP memory measurement or
acoustic/electrical attestation. External unobserved resets cannot be excluded.

Every preboot/program/bank/volume/mute/play/fault-clear operation checks its
actual regmap return. Complete table structure is validated before that table's
first I2C effect; malformed/truncated burst/comment forms and unsupported register
addresses refuse. Every first-program and warm-control error clears successful
status and stores a sticky negative result; later triggers cannot silently retry
that failed transaction. Partial written bytes cannot be undone. Async startup
errors appear in status and kernel log rather than returning later as a false
synchronous PCM success. Control callbacks propagate available errors too.

Success is published under the same mutex only AFTER all programming/control
writes and the fault clear complete. Generation increments only for a complete
fresh programming cycle. Normal HIZ/clock stop retains existing D4 load-once
behavior; PM suspend invalidates it so the next healthy start reprograms. Known
regulator pre-disable/disable/under-voltage/failure events invalidate status with
sticky EHOSTDOWN. Removal invalidates before PDN/supply retirement. This does not
claim observation of arbitrary external power or GPIO events.

Host tests extract the actual patched C functions, not a rewritten model, and
inject errors at all22 fresh-program and9 warm-control regmap boundaries. They
check sticky no-retry failure, malformed complete-table refusal, bulk/delay/comment
forms, pending/default/programmed JSON states, suspend reprogramming, supply
invalidation and generation overflow under ASan+UBSan. LeakSanitizer cannot run
under this environment's ptrace and is disabled; no leak claim is made. Kernel
probe/ALSA scheduling, concurrent PM/notifier behavior and actual audio require
independent kernel review and separately authorized board qualification.

The entire locked nine-patch series must prepare offline without fuzz. The
module is also cross-compiled and modposted using the existing6.18.60 AArch64
configuration/symbols in a private output directory; this is not a full new
kernel/image build or ABI/board qualification. No image/release is published.
Original source/build artifacts are read-only; private compile inputs exclude
initramfs/rootfs payloads. Source bundles include the public fixture and harness.

The supplied successful BCM patch log is also decisive: it reports build0000
after selecting the HCD and re-initializing the Murata controller. The corrected
checker requires that ordered sequence and absence of errors, rather than
inventing a nonzero-build requirement. A filename-selection line alone precedes
btbcm_patchram and is insufficient. This is observed loader evidence paired with
file pins, controller-UP and LE results, not a hash measurement of controller RAM.
