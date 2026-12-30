# Exact-image delta OS updates (design for review)

Status: measurements and proposal only. No updater, release format, signature rule, timer or device is changed by this branch. The patch-capable updater would ship in **0.7.3**; **0.7.4** would be the first release to offer small downloads. Candidate-archive deduplication is a separate compatibility migration.

## Recommendation and measurement

Use an existing casync **blob** index and a small, base-specific pack of missing chunks to reconstruct `root.img`. Keep the existing signed channel, signed-slot binding, final file hashes, inactive-slot staging, counted trial and rollback. Do not use filesystem-tree extraction for a delta: the output is the exact SquashFS byte stream, including its modes and xattrs.

The measured pair is the real 0.7.0 (`adb0bbb`) to 0.7.1 (`fa2fb6d`) slot root:

| Input | Bytes | SHA256 |
| --- | ---: | --- |
| 0.7.0 root.img | 546,320,384 | `7b30acd45c1af821ca1848b23829901418457a2a6be56560a2aa930ab9f7f62b` |
| 0.7.1 root.img | 546,324,480 | `fb16df25235607066b8196a152ad5abe018870a82e9ca639b1a844ef382b45c4` |

Host: Linux x86_64, AMD Threadripper PRO 3995WX. Times are warm-cache host measurements, not Mirror predictions. Reconstruct times below are the median of three sequential runs including `sync -f` of the output; peak RSS is the maximum of those runs. Every output was independently SHA256-checked. No reflink/sparse-output shortcut was used for casync. This measures reconstruction and output sync, not the whole durable updater transaction.

| Method | Transfer bytes, including its index/pack framing | Construct seconds / peak RSS | Reconstruct seconds / peak RSS |
| --- | ---: | ---: | ---: |
| casync, 16/64/256 KiB min/avg/max, SHA256, zstd chunks | **2,179,584** | 5.28 / 6,316 KiB | **7.16 / 5,288 KiB** |
| Experimental Gear CDC, avg 64 KiB | 2,112,402 | 3.48 / 16,680 KiB | 3.02 / 17,620 KiB |
| zstd `--patch-from`, level 3, one compression worker | 1,727,085 | 3.50 / 1,109,996 KiB | 1.40 / **1,066,036 KiB** |
| Full root.img | 546,324,480 | Existing build | Existing streamed download |

The casync transfer is 336,384 bytes of `.caibx` plus 1,843,200 bytes of deterministic USTAR: 1,822,830 bytes in 23 compressed chunk files and 20,370 bytes of framing/padding. That is about **99.60% less root-image data** for this pair. It excludes ordinary channel/signature/HTTP headers and unchanged slot files. The Gear program is a measurement-only prototype, **not** casync/desync algorithm or wire compatibility; its average-parameter sweep was 32/64/128/256 KiB, requiring 1,915,049 / 2,112,402 / 2,440,970 / 2,658,055 bytes respectively.

The existing owner OS-install unit has `MemoryMax=512M`. Zstd patch reconstruction's observed RSS is over twice that budget; a `-M512MB` decoder attempt refused this frame, while `-M1024MB` completed. Its smaller patch does not justify widening the unit or consuming roughly half of the Mirror's 2 GiB for the decoder alone. Casync fits the current budget by a large margin in this measurement. ARM64 packaging, actual cgroup memory and eMMC time under the normal display/camera load remain required tests; this pair does not establish savings for future images or builds with different reproducibility settings.

The tested CLI was locally extracted Debian `casync 2`, package `2+20201210-2+b2` (no host installation), with existing host libraries; zstd was 1.5.7. Package SHA256: `8d434a10e61a018d61c69d6f480baa601ec1e2d4225bba56593f812df43243e2`; binary SHA256: `185f20809fbcfc942b8583e5b0c9c11be42b7b1b0398ea32547aa9c60428ab49`. This is a versioned measurement, not a claim about upstream maintenance or ARM binary equivalence.

Upstream documents [casync's chunk/index/seed model](https://github.com/systemd/casync#readme) and [zstd's patch/dictionary and decoder-memory options](https://github.com/meta/zstd/blob/dev/programs/zstd.1.md). The casync package successfully reconstructed using a held seed fd through `/proc/self/fd/N`; output-fd and sandbox integration still need implementation tests.

## Signed optional offer, unchanged full path

Keep channel `schema:1` and `slot.json` unchanged. Add an optional, strictly parsed `delta` field to the **signed channel**, initially for `root.img` only. Old updaters ignore the extension and use the still-published full flat assets. New updaters never need a second signing key, an unsigned discovery document or a new release authority.

Proposed shape (numbers/hashes shown as metavariables):

```json
{
  "delta": {
    "schema": 1,
    "algorithm": "casync-blob-v1",
    "file": "root.img",
    "index": {"file": "root.img.caibx", "bytes": 336384, "sha256": "TARGET_INDEX_SHA256"},
    "bases": [{
      "bytes": 546320384,
      "sha256": "BASE_ROOT_SHA256",
      "pack": {"file": "root.img.from-BASE_ROOT_SHA256.chunks.tar", "bytes": 1843200, "sha256": "PACK_SHA256"}
    }]
  }
}
```

The target length/hash come only from the verified `slot.json` entry; the delta cannot override them. At most three exact base pins, one index and one pack per selected base. References are canonical release-relative filenames, no path traversal, scheme, authority, query or redirect. The updater constructs their URLs under the admitted channel's existing `base_url` and uses the **existing transport context**, including developer-origin private CA, no-proxy/redirect rules, role separation and replay floor. Casync must not fetch from the network itself.

The index fixes the tested SHA256 blob format and 16/64/256 KiB chunk parameters. The deterministic USTAR pack has regular files only, flat names `[0-9a-f]{64}.cacnk`, fixed uid/gid/mtime and no links, directories, PAX/GNU extensions or duplicate names. A confined unpacker places each validated name under its four-hex-prefix directory in a private local chunk store. An outer signed byte/hash pin authenticates both artifacts; the decoder also validates chunk contents and the parent checks the complete output hash. Invalid optional metadata means use the full-file path; it never weakens a required channel/slot/signature refusal.

Suggested initial optimization bounds: index <=8 MiB, pack <=64 MiB, <=4096 pack entries, each compressed chunk <=300 KiB, target <=the existing `MAX_FILE` bound. Check the index's row count and total target length before decode. Any unsupported parameter, limit breach or projected transfer not smaller than the full file skips the optimization. These are deliberate optimization limits, not new limits on full updates.

## Apply and failure semantics

1. Hold the existing mutation lock and use the existing active-slot/control-block admission. Open the **currently booted slot's stored root.img**, read-only, before touching the inactive slot. Never seed from its writable `/var` layer, per-unit firmware, userdata or owner files. Compare the actual seed bytes/hash with a signed base pin; absent/mismatching base means full download. Keep the fd, not a caller-supplied path.
2. Clear interrupted staging and the inactive slot through today's loud `clear()` behavior. Reserve at least the existing full target-file space plus the bounded index/pack scratch space; low network usage does not reduce the space required for a complete new slot.
3. Stream the index and selected pack through the existing hash/size-checked downloader. A missing patch, timeout, bad hash, malformed pack/index, missing chunk, decoder failure or reconstruction mismatch falls back automatically to the full root.img **from that same admitted release**. Do not redetect Latest midway through the transaction.
4. Run the decoder in an unprivileged, no-network sandbox with private scratch and an explicit memory budget; target 128 MiB for the helper and retain the existing 512 MiB owner-job limit. The parent controls input/output fds, waits for worker retirement and then verifies the exact output size/SHA256 against `slot.json`. Do not run tar extraction as root or give a general decoder root filesystem authority. The current prototype is not that sandbox implementation.
5. On patch failure, remove the partial root and optimization scratch before starting the full-file stream. If cleanup cannot be proved, refuse loudly rather than renaming over leftovers. Owner cancellation, lost authorization, ENOSPC or an unremovable file is not a reason to blindly continue a fallback. Report the real failure; never arm a trial on a partial or unverified result.
6. Files already identical to a target slot pin can be copied locally from held active-slot fds, verifying bytes/hash while copying. In this measured pair Image/dtb/initrd are unchanged; this avoids another ~42 MB of otherwise unnecessary download. A changed non-root slot file still uses today's full download in v1.
7. Once all files, slot manifest, channel and signature are verified and fsynced, perform today's staging rename and control-block/trial flow unchanged. Decoder output is never used in place; the running slot is never modified. Interrupted construction is an ordinary interrupted staging directory, cleared on retry. Boot-ok, bad-version handling and counted rollback remain unchanged.

Expose `preparing`, `reusing`, `patching`, `verifying`, `fallback` and ordinary `downloading` evidence without promising that network bytes equal final slot bytes. Log a bounded fallback reason, then show the full-transfer progress if fallback starts. No silent `ignore_errors`, no new automatic-install consent, no timer/apply-policy change. A failure of the required signed channel or slot remains fatal: fallback is only an optimization fallback after admission.

## Candidate-tar duplication: separate format migration

Today's candidate archive authenticates the A/B members **inside** `image/ab-slot/` through its exact `release-manifest.json` inventory. `image/make-candidate.py`, `scripts/make-os-channel.py`, `prepare-os-release` and lemonshatter's `installer/ab_release.py` depend on that closure. The informational `ab-slot-descriptor.json` is not an independent trust anchor. Deleting embedded files alone would break that chain.

Measured 0.7.1 has 588,288,399 bytes in five embedded slot files (588,292,096 bytes with tar framing). Archive plus flat assets currently totals 1,716,214,159 bytes. Removing that duplicate copy would bring it to about 1,127,922,063 bytes before adding the small new binding; exact tar alignment/metadata will change the final number. This saves upload/storage, not the current OS updater's download (it already uses flat assets).

Proposed format 2 keeps an authenticated `image/external-ab-slot.json` inside the generic archive. Its bytes are pinned by the archive's release manifest, and it pins the exact slot manifest, slot build receipt and all flat file sizes/hashes, plus the approved release repository/tag. The signed release statement/descriptor still binds the archive and manifest. New lemonshatter fetches flat assets by those authenticated pins and freezes the effective input closure; it keeps the exact archive inventory separate from the external closure rather than pretending fetched files were tar members.

Use a distinct format/descriptor version and a clear minimum-installer requirement. Old installers must refuse the new mode clearly; existing pinned releases remain untouched. New installers should retain format-1 support. Update release tooling and installer tests together before publishing format 2; retaining both full and flat-only candidate assets during migration saves nothing until old format-1 publication is deliberately retired. Do not couple this migration to 0.7.3/0.7.4 delta delivery unless both compatibility gates are ready.

## Delivery gates

- Review this design and pin the chosen casync source/build/dependency closure for ARM64. Review every parser/sandbox/fd boundary before deployment; the measurement prototype is not a decoder to ship.
- 0.7.3: ship optional-offer parsing, bounded worker, automatic full fallback and unchanged-file local copy while full flat assets remain authoritative and available.
- 0.7.4: publish an index and base pack for the exact qualified 0.7.3 root, alongside full files. Missing or incompatible base uses full transfer.
- Test real signed-channel happy path, no patch, unknown algorithm, wrong base, truncated/corrupt index/pack/chunk, hostile tar names/types/counts, missing chunks, output length/hash mismatch, cancellation, ENOSPC, unremovable staging, worker death/timeout/OOM and expired authorization. Failure injections must prove no trial armed before complete verification and a correct full fallback where permitted.
- Run the real owner/timer units and current sandbox/cgroup limits in QEMU. Re-run on the Mirror with normal compositor/camera/presence load; record peak cgroup memory, wall time and eMMC/network bytes. Then qualify two owner-page forwards and forced-health rollback with the patched slot. Local x86 measurements do not clear those gates.

Measurement tools are in [scripts/bench](../scripts/bench/README.md). Durable raw results and rerun scripts for this review live under `mirror-notes/code-lulu-reviews/delta-070-071/`; the aggregate is `measurements.json`. No production or device action was performed for these measurements.
