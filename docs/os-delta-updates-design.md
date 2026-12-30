# Exact-image delta OS updates (design for review)

Status: accepted design; the bounded production implementation is under independent review. Runtime and release-side behavior are documented in [Optional exact-image OS deltas](os-delta-updates.md). No release or device qualification is conferred. The patch-capable updater would ship in **0.7.3**; **0.7.4** would be the first release to offer small downloads. Candidate-archive deduplication is a separate compatibility migration.

## Recommendation and measurement

Use a deterministic **exact-base COPY/DATA recipe and a raw literal pack**, generated on the release build host. The device performs no chunk matching, tar extraction, chunk-store traversal or native patch decoding. It validates the entire recipe, hashes the held seed in full, copies bounded ranges with stdlib `pread`/`pwrite`, fsyncs, then verifies the exact `slot.json` output hash. Keep the signed channel, signed-slot binding, inactive-slot staging, counted trial and rollback unchanged. Do not use filesystem-tree extraction: the output is the exact SquashFS byte stream, including modes and xattrs.

The measured pair is the real 0.7.0 (`adb0bbb`) to 0.7.1 (`fa2fb6d`) slot root:

| Input | Bytes | SHA256 |
| --- | ---: | --- |
| 0.7.0 root.img | 546,320,384 | `7b30acd45c1af821ca1848b23829901418457a2a6be56560a2aa930ab9f7f62b` |
| 0.7.1 root.img | 546,324,480 | `fb16df25235607066b8196a152ad5abe018870a82e9ca639b1a844ef382b45c4` |

Host: Linux x86_64, AMD Threadripper PRO 3995WX. These are warm-cache workstation measurements, **not Mirror predictions**. The recipe applier's median of three serial runs includes full seed SHA256, raw-pack SHA256, copying, output fsync and final target SHA256. Every result also passed an independent SHA256 check outside the measured process. No reflink or sparse-output shortcut is used.

| Method | Download bytes, including its recipe/index and pack | Reconstruct seconds / peak RSS |
| --- | ---: | ---: |
| **Exact-base recipe, build-side Gear avg 4 KiB** | **1,131,459** | **1.59 / 19,736 KiB** |
| Exact-base recipe, build-side Gear avg 64 KiB | 1,861,178 | Not selected for apply timing |
| Historical casync, 16/64/256 KiB min/avg/max, zstd chunks | 2,179,584 | 7.16 / 5,288 KiB |
| Historical Gear CDC with runtime matching, avg 64 KiB | 2,112,402 | 3.02 / 17,620 KiB |
| Historical zstd `--patch-from`, level 3 | 1,727,085 | 1.40 / **1,066,036 KiB** |
| Full root.img | 546,324,480 | Existing streamed download |

The selected exact-base artifact is **1,142 bytes of JSON (13 coalesced operations) plus 1,130,317 raw literal bytes**. It reuses 545,194,163 local bytes and reduces root-image download by about **99.79%** for this pair. The 64 KiB build-side match yields 1,028 recipe bytes plus 1,860,150 literal bytes (11 operations). Both granularities produced byte-identical recipe, pack and pin files in two independent builds. No clocks, host paths or timestamps are serialized. The Gear matcher is an experimental build-side algorithm, not casync/desync compatibility; the device does not need to reproduce its chunk boundaries.

Selected applier median components were 0.55 s for the **full seed hash**, 0.48 s for copy plus fsync, and 0.56 s for the final output hash; the median total is 1.59 s. Component medians are reported separately and need not sum exactly to the median total. The seed hash costs about 546 MB of reads even when download is only 1.13 MB. **Mirror seed-hash/eMMC time, cgroup peak memory and loaded-display latency remain unmeasured and are required device gates.**

The prototype retains the owner OS-install unit's existing `MemoryMax=512M`. It introduces no native runtime decoder or dependency. Its fixed data buffer is 1 MiB; the whole bounded recipe/operation list is validated before any output mutation. Historical zstd reconstruction exceeded 1 GiB RSS and refused with `-M512MB`; its smaller-than-full transfer does not justify widening the unit. The previous casync/native-CDC measurements remain comparison evidence, not deployment recommendations. Raw literals avoid a second decompressor over already zstd-compressed SquashFS blocks.

Raw results and timed commands: `mirror-notes/code-lulu-reviews/delta-exact-070-071/final/`; historical comparisons: `mirror-notes/code-lulu-reviews/delta-070-071/`. The final recipe and pack must be regenerated from a frozen source and compared during artifact review. Future image pairs can have different savings.

## Signed optional offer, unchanged full path

Keep channel `schema:1` and `slot.json` unchanged. Add an optional, strictly parsed `delta` field to the **signed channel**, initially for `root.img` only. Old updaters ignore the extension and use the still-published full flat assets. New updaters never need a second signing key, an unsigned discovery document or a new release authority.

Proposed shape (numbers/hashes shown as metavariables):

```json
{
  "delta": {
    "schema": 1,
    "algorithm": "exact-base-recipe-v1",
    "file": "root.img",
    "bases": [{
      "bytes": 546320384,
      "sha256": "BASE_ROOT_SHA256",
      "recipe": {"file": "root.img.from-BASE_ROOT_SHA256.recipe.json", "bytes": 1142, "sha256": "RECIPE_SHA256"},
      "pack": {"file": "root.img.from-BASE_ROOT_SHA256.literal.pack", "bytes": 1130317, "sha256": "PACK_SHA256"}
    }]
  }
}
```

The target length/hash come only from verified `slot.json`; the recipe cannot choose another target. At most three exact base pins, one recipe and one pack per selected base. References are canonical release-relative filenames, no path traversal, scheme, authority, query or redirect. Construct URLs under the admitted channel's existing `base_url` and use the **existing transport context**, including developer-origin private CA, no-proxy/redirect rules, role separation and replay floor. Admission/signature/rollback authority is unchanged.

Recipe v1 has the exact keys `schema`, `algorithm`, `base`, `target`, `pack`, `ops`. Pins contain exactly integer `bytes` and lowercase SHA256. Base, pack and target header pins must equal the admitted offer and `slot.json`, not just a self-consistent recipe. Each operation is exactly `{op: COPY|DATA, dst, offset, bytes}` with true integers, positive length and nonnegative offsets. `COPY` reads the held base fd; `DATA` reads the raw pack fd. Validate **all operations before any output write or truncate**: destination offsets ascend contiguously from zero, without gaps or overlaps, and cover exactly the target; source ranges fit the appropriate pinned source size. Unknown fields, duplicates, floats, bools, unsupported schema/algorithm, overflow or malformed JSON refuse the optimization.

Optimization ceilings: recipe <=8 MiB, raw pack <=64 MiB, <=65536 operations, target <=the existing production `MAX_FILE`. Compare projected recipe+pack transfer with full bytes; skip if it is not smaller. The measurement prototype also has an 8 GiB image ceiling, which is not a proposal to change the product's `MAX_FILE`. A bad optional offer means use the full path; it never weakens any required channel, slot or signature refusal. The raw pack has no tar entries, paths, links or per-chunk directory layout to extract.

## Apply and failure semantics

1. Hold the existing mutation lock and use the existing active-slot/control-block admission. Open the **currently booted slot's stored root.img**, read-only, before touching the inactive slot. Never seed from its writable `/var` layer, per-unit firmware, userdata or owner files. Hash the entire held seed before the first COPY and compare its size/SHA256 with a signed base pin; absent/mismatching base means full download. Keep the fd, not a caller-supplied path.
2. Clear interrupted staging and the inactive slot through today's loud `clear()` behavior. Reserve at least the existing full target-file space plus the bounded recipe/pack scratch space; low network usage does not reduce the space required for a complete new slot.
3. Stream the selected recipe and raw pack through the existing hash/size-checked downloader. A missing patch, timeout, bad hash, malformed recipe, source-range failure, copy failure or reconstruction mismatch falls back automatically to the full root.img **from that same admitted release**. Do not redetect Latest midway through the transaction.
4. Execute the fully range-checked copy list in the updater using only its held seed, pack and new staging-output fds. Hash the seed and pack before the first write. Use a fixed buffer, preserve the existing 512 MiB owner-job limit, fsync output and compare its full size/SHA256 with `slot.json`. No new native helper, decoder sandbox, filesystem extractor or network-capable patch process is needed. The measurement prototype is not production updater code.
5. On patch failure, remove the partial root and optimization scratch before starting the full-file stream. If cleanup cannot be proved, refuse loudly rather than renaming over leftovers. Owner cancellation, lost authorization, ENOSPC or an unremovable file is not a reason to blindly continue a fallback. Report the real failure; never arm a trial on a partial or unverified result.
6. Files already identical to a target slot pin can be copied locally from held active-slot fds, verifying bytes/hash while copying. In this measured pair Image/dtb/initrd are unchanged; this avoids another ~42 MB of otherwise unnecessary download. A changed non-root slot file still uses today's full download in v1.
7. Once all files, slot manifest, channel and signature are verified and fsynced, perform today's staging rename and control-block/trial flow unchanged. Recipe output is never used in place; the running slot is never modified. Interrupted construction is an ordinary interrupted staging directory, cleared on retry. Boot-ok, bad-version handling and counted rollback remain unchanged.

Report **downloading bytes** (recipe + raw pack + any fallback) separately from **reusing bytes** (local COPY). For this pair an owner could see “downloaded 1.13 MB, reused 545 MB”. Expose preparing, reusing, verifying and fallback phases without counting local copies as network transfer. Log a bounded fallback reason, then show the full-transfer progress if fallback starts. No silent `ignore_errors`, no new automatic-install consent, no timer/apply-policy change. A failure of the required signed channel or slot remains fatal: fallback is only an optimization fallback after admission.

## Candidate-tar duplication: separate format migration

Today's candidate archive authenticates the A/B members **inside** `image/ab-slot/` through its exact `release-manifest.json` inventory. `image/make-candidate.py`, `scripts/make-os-channel.py`, `prepare-os-release` and lemonshatter's `installer/ab_release.py` depend on that closure. The informational `ab-slot-descriptor.json` is not an independent trust anchor. Deleting embedded files alone would break that chain.

Measured 0.7.1 has 588,288,399 bytes in five embedded slot files (588,292,096 bytes with tar framing). Archive plus flat assets currently totals 1,716,214,159 bytes. Removing that duplicate copy would bring it to about 1,127,922,063 bytes before adding the small new binding; exact tar alignment/metadata will change the final number. This saves upload/storage, not the current OS updater's download (it already uses flat assets).

Proposed format 2 keeps an authenticated `image/external-ab-slot.json` inside the generic archive. Its bytes are pinned by the archive's release manifest, and it pins the exact slot manifest, slot build receipt and all flat file sizes/hashes, plus the approved release repository/tag. The signed release statement/descriptor still binds the archive and manifest. New lemonshatter fetches flat assets by those authenticated pins and freezes the effective input closure; it keeps the exact archive inventory separate from the external closure rather than pretending fetched files were tar members.

Use a distinct format/descriptor version and a clear minimum-installer requirement. Old installers must refuse the new mode clearly; existing pinned releases remain untouched. New installers should retain format-1 support. Update release tooling and installer tests together before publishing format 2; retaining both full and flat-only candidate assets during migration saves nothing until old format-1 publication is deliberately retired. Do not couple this migration to 0.7.3/0.7.4 delta delivery unless both compatibility gates are ready.

## Delivery gates

- Review the exact-base recipe parser, all-ops-before-write validation, held-fd and transport boundaries before deployment. No casync/native runtime dependency is proposed. The generator runs only in the release build pipeline, never on the Mirror; regenerate twice and compare recipe/pack bytes during artifact review.
- 0.7.3: ship optional-offer parsing, bounded stdlib copy application, automatic full fallback and unchanged-file local copy while full flat assets remain authoritative and available.
- 0.7.4: publish a recipe and raw pack for the exact qualified 0.7.3 root, alongside full files. Missing or incompatible base uses full transfer.
- Test real signed-channel happy path, no recipe, unknown algorithm, wrong base, truncated/corrupt recipe or pack, too many operations, invalid header pins, gaps, overlaps, unsorted destinations, ranges beyond base/pack/target and incomplete coverage. Every preflight failure must prove zero output writes/truncates, including a different target hash than `slot.json`. Also test output length/hash mismatch, cancellation, ENOSPC, unremovable staging, copy interruption/timeout/OOM and expired authorization. Failure injections must prove no trial armed before complete verification and a correct full fallback where permitted.
- Run the real owner/timer units and current sandbox/cgroup limits in QEMU. Re-run on the Mirror with normal compositor/camera/presence load; record peak cgroup memory, wall time and eMMC/network bytes. Then qualify two owner-page forwards and forced-health rollback with the patched slot. Local x86 measurements do not clear those gates.

Measurement tools are in [scripts/bench](../scripts/bench/README.md). Durable raw results and rerun scripts for this review live under `mirror-notes/code-lulu-reviews/delta-070-071/`; the aggregate is `measurements.json`. No production or device action was performed for these measurements.
