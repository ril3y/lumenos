# Optional exact-image OS deltas

The 0.7.3 updater can reconstruct a new `root.img` from an exact committed booted-slot base and a signed optional COPY/DATA recipe. Full flat files remain available and authoritative. The first published delta offer is planned for 0.7.4, after the real-unit and hardware gates. This source change does not qualify or publish a release.

The existing channel signature, role, source policy, replay floor, slot manifest pins, mutation lock, active-slot guard, counted trial, health verdict and rollback are unchanged. Old channels remain valid; old updaters ignore the optional `delta` extension and fetch full files. The exact signed offer shape and measurement evidence are in [the design](os-delta-updates-design.md).

The runtime library is `/usr/local/lib/lumenos-update/os_delta.py`. It accepts only canonical UTF-8 JSON with sorted keys, compact separators and one trailing newline. It bounds input structure before JSON allocation, then checks at most 65,536 operations and every source/destination range before any output write. It uses one-MiB buffers, hashes the full held seed and literal pack before copying, never truncates an existing file, fsyncs the new output and checks its exact signed target hash. Its maximum image size remains the updater's four-GiB limit. It runs no patch decoder, scanner, extractor or external process.

The updater opens the committed booted slot's stored files before clearing the inactive slot. It never reads the mutable var layer as a seed. Matching unchanged files can be copied locally after verifying their complete pinned bytes. A selected root recipe and pack are downloaded through the already admitted transport context. Scratch lives at `/lumenos/userdata/os-update/.delta-scratch`, outside the published slot. Reservation includes the entire target slot, existing margin, recipe and pack. Scratch and any refused partial output must be removed before full fallback. Interrupted scratch is removed on the next apply; a failed removal aborts with its error.

Only invalid optimization data, a missing optional object (404/410), or an optional network timeout permits full fallback. An overlong optional response is stopped at the declared bound plus one byte and discarded. An admitted source or update-policy change, TLS or redirect failure, required signature/manifest refusal, cancellation, storage I/O error, ENOSPC, or unprovable cleanup aborts the transaction without arming a trial. An EIO while reading the booted seed deliberately aborts the attempt with no automatic full fallback. Repeated attempts that select the same unreadable seed remain blocked until its underlying storage fault is repaired; storage failure is never treated as an optimization miss. The fallback uses the same admitted release and source; it never fetches Latest again or changes roles.

Progress retains the existing downloading/verifying phases. Optional `transfer_phase` gives preparing, downloading, reusing, verifying or fallback detail. `downloaded_bytes` includes bytes received for a failed optimization plus its full fallback; `reused_bytes` counts successful local output reuse separately. The running byte bar has a conservative network upper bound and ends with the actual downloaded total. Local copy bytes never advance that bar. Old status documents remain accepted by the owner helper.

## Release-side preparation

Build the reviewed host-only scanner, then generate artifacts twice from frozen exact base and target files:

```sh
cc -O3 -std=c11 -Wall -Wextra -Werror scripts/bench/gear-cdc.c -o gear-cdc
python3 -I scripts/make-os-delta.py --seed old/root.img --target new/root.img \
  --scanner ./gear-cdc --out delta-a
python3 -I scripts/make-os-delta.py --seed old/root.img --target new/root.img \
  --scanner ./gear-cdc --out delta-b
```

Each --out must be a fresh, nonexistent directory. A failed generation may leave partial files; inspect them and use a fresh directory for retry. The tool does not remove existing or failed output automatically. Compare every artifact byte. Each complete directory contains `delta.json` and canonical base-hash-derived recipe/pack filenames. This matching algorithm runs only on the build host; it is not installed on the Mirror. Pass up to three `--delta-dir` arguments to `make-os-channel.py` or `prepare-os-release.py`. The tooling rechecks every artifact and recipe target against the authenticated slot, and copies only the exact signed references into the channel directory. The signing key and namespace are unchanged. `prepare-os-release --check-dir` refuses missing, changed or unlisted files; publication includes the admitted artifacts and compares their downloaded bytes.

No candidate format-2 migration is included. The generic archive still carries the original authenticated A/B closure.

## Remaining gates

Host tests cover canonical/parser ceilings, all-operations-before-write, exact fd reconstruction, signed staging, bad optional data, bounded response overflow, same-context private-CA fallback, real policy invalidation, storage/cancellation refusal, scratch cleanup, separate counters, deterministic generation and publication closure. Real owner/timer units under their unchanged sandbox and 512-MiB cgroup, then the Mirror under normal compositor/camera/presence load, must still be tested. Record cgroup peak memory, seed/eMMC time and network bytes; qualify two owner-page forwards and a forced-health rollback before broader rollout.
