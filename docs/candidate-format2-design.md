# Candidate format 2: authenticated external A/B assets

Status: design for independent review, not a format switch or implementation. This follows the separate archive migration in [the delta design](os-delta-updates-design.md#candidate-tar-duplication-separate-format-migration). It does not change the signed OS channel, slot schema, A/B trial/rollback, factory target permissions, host-tool trust, or 0.7.3/0.7.4 delta schedule.

## Result and size

Publish the five A/B files once, as the existing fixed flat release assets. Replace their embedded copies with `image/external-ab-slot.json`, authenticated by the archive manifest and the signed installer release statement. Keep the generic boot image, compressed ext4 root, image receipts, slot-build receipt, kernel/source files and host-tool inventory in the archive. The factory installer still needs the generic assets; this proposal removes only `image/ab-slot/{slot.json,Image,imx8mm-mirror.dtb,initrd,root.img}`.

A read-only model of the real 0.7.1 candidate gives:

| Bytes | Current format 1 | Proposed format 2 model |
| --- | ---: | ---: |
| Installer archive | 1,127,925,760 | 539,637,760 |
| Five flat assets | 588,288,399 | 588,288,399 |
| Archive plus five flat assets | 1,716,214,159 | 1,127,926,159 |
| Archive member count | 220 | 216 |

The modeled external binding is 1,151 bytes. The corrected model regenerates the exact manifest inventory and sums (skipping every file whose basename is `SHA256SUMS`, matching package-system), includes each 512-byte member header/padding and tar's 10,240-byte record alignment, and checks that its formula reproduces the existing archive size exactly. Savings are **588,288,000 bytes (34.28% of the compared upload)**. Removed members occupy 588,292,096 framed bytes; new metadata and alignment explain the difference. These are archive-plus-five-file totals, not an asserted complete future release upload: descriptor, statement, signature, channel and other small control assets must be enumerated and measured in the implementation's publish dry run. A statement remains bounded at 128 KiB and its signature at 16 KiB.

Source archive SHA256: `fead202c330a8538c2311d6f714b6886aa7a77e0f7e2390ec21f2e8b2ef0c267`; manifest `4a4a8857562b117e7ef29ed537bbcbcd160039345617e92da8c89cab105b991d`; slot `ca4137a48199afcb6995b1a22822dd2e279c17ba9ad4af39fb254284d21eeef6`. This is an unsigned size model, not a regenerated candidate or a publication proposal for the existing 0.7.1 tag. Raw model, metadata examples and rerun script are retained in `mirror-notes/code-lulu-reviews/candidate-format2-071/review-fixes/` (the original model is historical and included a nested sums row).

This saves publisher transfer/storage. An existing Mirror already downloads the flat set, so its full-update download does not shrink. A new factory installer downloads approximately the same aggregate payload as a format-1 installer: a smaller archive plus the newly separate slot downloads. Publishing both complete archive formats for one build postpones the saving.

## What current consumers assume

LumenOS source was read at `ab854a0b71c4ac6ce21b3a541a3545bcbafb57a4`. The locally available public lemonshatter source was read at `8bca270ecdafae4909dc08ae3135403794c6eae1`, tree `0098618c08447b5db8d987624d601277d01f3b95`; this is a local snapshot, not a claim about a newly fetched remote head.

| Consumer | Current closure |
| --- | --- |
| `scripts/build-system.sh`, `scripts/package-system.py` | Build the slot before the bundle, copy all five files to `image/ab-slot/`, copy `image/ab-slot-build.json` and `tools/ab-1/`, then hash the actual archive inventory. |
| `scripts/package-download.py` | Exports the exact schema-1 manifest inventory as deterministic regular-file-only USTAR, then verifies the archive. |
| `image/make-candidate.py` | Rehashes the archive, binds every image/kernel member to this build, validates the slot/receipt/rootfs link, then extracts flat files from those authenticated members. |
| `scripts/make-os-channel.py: candidate_slot` | Descriptor/archive pin → manifest hash → `image/ab-slot/*` rows → flat file hashes. The informational slot descriptor supplies no authority. |
| `image/prepare-os-release.py` | Repeats candidate admission, signs the OS channel in `lumenos-os-update`, and checks it with the device parser. This is not an installer release signature. |
| `image/make-release-statement.py` | Strict schema-1 descriptor, exact archive inventory, slot/receipt/tools cross-checks; emits the installer statement to sign in `lumenos-release`. |
| `image/publish-candidate.sh` | Checks flat hashes against archived rows before upload; reads back the tar/channel. It currently rewrites the descriptive candidate descriptor's `published` field afterward. |
| lemonshatter `installer/releases.py` | Pinned tar download and exact-inventory unpack; archived files are verified against `release-manifest.json`. |
| lemonshatter `installer/ab_release.py` | A descriptive selection from a statement or legacy profile; requires archived slot rows, then freezes five files from `bundle/image/ab-slot/`. Executable inputs come from the installed application. |
| lemonshatter Rust `device-core/src/{release_descriptor,release_statement,verified_release,ab1_release}.rs` | Signature and supported-tool admission construct typed verified selection; the manifest requires the embedded slot prefix. |
| lemonshatter `src-tauri/src/prepared_artifacts/{ab1,preflight}.rs`, `native-controller/src/artifact_courier/ab1.rs` | Independently reopens source/courier metadata and files, validates the manifest/slot/receipt, hashes and retains sources through the operation. These paths also assume embedded slot members. |

Deleting archived files or editing only Python's freezer therefore fails both the release-tool chain and independent native admission. Downloading extra files into `bundle/image/ab-slot/` and adding them to the archive manifest would falsely describe what the tar contained. That is expressly forbidden.

## Exact format dispatch

Use a deliberate version branch, never infer the format from a missing file:

- Format 1 remains byte-compatible: candidate descriptor schema 1, installer statement schema 1, release manifest schema 1, embedded slot set. Its old pinned releases remain untouched.
- Format 2 uses candidate descriptor schema 2, installer statement schema 2 and release manifest schema 2. The statement kind remains `lumenos-release-statement`; its signature namespace/principal remain `lumenos-release`. `slot.json` and the OS channel remain schema 1.
- Schema-2 candidate descriptor retains the existing base fields/receipt semantics and adds exactly `ab_slot_source` below. No derived-image receipt or parent-rootfs support is implied.
- Descriptor schema 2 is the single installer-format gate. Do not add a redundant `minimum_installer` field or infer capability from the product version. The bridge installer maps an otherwise authenticated unsupported schema to a typed “unsupported release format; upgrade lemonshatter” refusal before payload fetching/composition. Release notes name the actual installer release that supports format 2.
- The schema-2 signed statement embeds and hashes the canonical schema-2 descriptor as today. Its existing `ab1` rows remain explicit (`layout`, `tool_protocol`, `slot_json`, `slot_build`, four `slot_files`) and must agree with the external metadata. It must never accept schema 1 plus optional external fields as an alternative representation.
- `ab_slot_source` is exactly `{"kind":"external-ab-slot","member":"image/external-ab-slot.json","bytes":N,"sha256":H}`. `N` is 1..64 KiB, `H` is lower-case hex64. The release manifest must contain that member/hash, and the archive must contain those exact bytes.
- New `.release.json` download records also use schema 2; their existing repository/tag/asset/archive/manifest pins retain the same meanings. Installer dispatch accepts exactly supported schema 1 or 2, rather than silently coercing either one.
- Retain the contract-based archive basename `lumenos-mirror-TAG.tar` (plain basename within the existing 150-character limit, checked before output); no format suffix is added. The authenticated schema, not the filename, dispatches the format. New tags only; never replace an already published format-1 archive. Candidate output directories contain one explicitly selected format. Simultaneous format publication is not needed for the migration.

Parsers reject unknown/duplicate fields at every level, bool-as-int, malformed/oversized integers, noncanonical identity/path fields, unsupported kinds and mixed schemas. Canonical descriptor serialization remains sorted keys, two-space indentation, ASCII escapes and a terminal newline. Exact raw manifest/member bytes, not re-encoded equivalents, supply the file hashes.

## External metadata, with no hash cycle

The archived metadata has exactly this schema (metavariables stand for values, not literal JSON):

```text
{
  schema: 1,
  kind: "lumenos-external-ab-slot",
  layout: "ab-1",
  release: {
    repository, tag, version, source_commit, kernel_release
  },
  slot_files: {
    "slot.json": {bytes, sha256},
    "Image": {bytes, sha256},
    "imx8mm-mirror.dtb": {bytes, sha256},
    "initrd": {bytes, sha256},
    "root.img": {bytes, sha256}
  },
  slot_build: {
    member: "image/ab-slot-build.json", bytes, sha256
  }
}
```

The five keys are fixed asset basenames; there is no URL, arbitrary asset field, nested path, mirror list or fallback origin. URLs are derived only as `https://github.com/REPOSITORY/releases/download/TAG/NAME`, using the already admitted repository/tag and fixed `NAME`. `latest`, owner-supplied URL overrides and CDN URLs persisted as identity are refused. Existing restricted HTTPS GitHub redirect handling and no-proxy transport apply to each file.

The slot manifest is bounded at 1 MiB; each payload uses the existing 4 GiB ceiling, with checked aggregate arithmetic and disk planning before any download. The external metadata itself is limited to 64 KiB. Repository/tag/source/version/kernel must equal the descriptor and signed statement, the slot manifest, and the archived slot-build receipt wherever the same value exists. The external five-row pins must equal the signed statement's slot rows and the slot manifest's four payload rows. `slot_build` must equal its archived member, manifest hash and statement row. The source ext4/rootfs and image-receipt links remain mandatory.

Format-2 archives must have **zero** `image/ab-slot/` members and exactly one external metadata member. `image/ab-slot-build.json` stays archived, not a sixth network payload; it is small and binds slot creation to image receipts. `tools/ab-1/` remains in the archive as provenance/inventory. No external host executable, package, patch or producer may be selected or executed.

Generation order prevents a cycle: build/validate slot and receipt → produce external metadata → produce exact archive manifest/sums and tar → produce descriptor containing archive/manifest/external pins → produce and sign installer statement. External metadata never contains its archive/descriptor hash. The signed OS channel is generated separately from the same admitted five flat files.

## Installer source custody

A verified release selection carries an explicit `Embedded` or `External` slot-source enum. For schema 2, admit the bounded external metadata only after authenticating the archive's exact inventory and its metadata member. It produces a typed expected external closure, separate from the archive's file map. It cannot construct native write authority by itself.

The new acquisition path:

1. Verify the exact installer statement signature in `lumenos-release` against the installer's actual trust store and supported-format/tool policy. Preserve the existing independent GUI/native verification; Python's statement parse remains descriptive only.
2. Download/unpack the smaller archive with its pinned bytes/hash and exact manifest inventory. Never fetch external payload before the external binding passes the archive/signature chain.
3. Validate every external row, identity, total budget and receipt cross-link before source I/O. Plan space for downloaded assets, frozen copies, producer userdata, compact output and native courier at their existing simultaneous peak; a smaller tar does not eliminate these copies.
4. Stream the five files sequentially into a separate private cache, keyed by statement and external-binding hashes. Fixed names, private owned directories, `O_EXCL|O_NOFOLLOW` partials, bounded reads, exact sizes/hashes, fsync, atomic publication and an `INCOMPLETE` marker apply. Reuse requires revalidation, not a download-receipt claim. Redirect failure, truncation, extra bytes, mismatch, cancellation or deadline leaves no admissible complete set. Do not fall back to a different tag, stale statement, unsigned source or generic rootfs conversion.
5. Freeze the exact five expected sources through the existing held-fd `freeze_slot` machinery; keep inputs until confirmed producer retirement. Metadata bytes/receipt come from the authenticated archive; executable closure comes from a fixed installed protocol table. Content-addressed cache and copy receipts remain untrusted transport data.
6. GUI courier publication copies authenticated metadata and five held inputs into clearly distinct fixed locations: archived provenance stays under its archive-relative names, external slot inputs use `external/ab-slot/`. Native independently verifies the signed selection, original manifest, external metadata, slot/receipt linkage and every held file. It does not accept the GUI's “verified”, URL, cache receipt, effective inventory or mutable pathname as authority.
7. Native mutation/factory permissions, target binding, existing backup requirements, producer receipt validation, first-boot attestation and confirmed-retirement cleanup retain their current gates. Persist the selected format/external-binding in the canonical release-profile commitment; records/couriers bind that profile and the exact signed statement. Ensure every independent consumer reconstructs the same profile. There is no “flatten into manifest” compatibility shortcut.

Retain exact archive inventory and expected external inventory as separate typed objects in Python/Rust. A metadata member or courier is not proof that bytes came from an archive; only their independent pin/hash validation supplies admissible source data. The data-only tar remains non-executable.

## Host-tool compatibility is a separate floor

The local public installer supports only protocol `f4cb38b4f962ef19246ad02b48dabb47b113ed17c411ba5ddf89d5b2c18404a3`. The measured 0.7.1 archive names `8c76d5fc433e11d81b1d7d53b215716a9b100c2ce66f2c66af10d9eeab65b2e6`. They already differ before any format-2 change. A new external fetcher cannot make that release executable by weakening the protocol gate.

Ship a finite compiled table of supported protocol digests → fixed installed tool closures, each reviewed and source-pinned. Preserve the current installed legacy closure/profile for existing supported format-1 releases, including the pinned 0.6.0 path. A newer closure is a new package input; a signed release may select only an already installed, explicitly supported entry. It may never supply host code, an import path or an arbitrary tool root. If retaining one closure is sufficient for a given release, prove that with its exact existing protocol pins; do not assert it from a generic fd-capable boolean. Refresh both Python and Rust constants/fixtures and package manifests together.

## Publication and compatibility sequence

1. Land installer format dispatch, typed external closure, transport/freezer/courier/native validators and finite host-tool policy behind explicit format support. Keep the legacy compiled selection and format-1 fixtures working.
2. Release the installer with clear unsupported-format diagnostics and its actual release label. Current old binaries are safe to refuse schema 2, but they cannot be retroactively taught new wording: their parser failures are presently classified as generic invalid/untrusted signature. This is a real limit, not a promise that existing binaries will show the desired upgrade message. The bridge release must distinguish a validly signed but unsupported schema/tool policy as compatibility failure, without permitting an unsigned positive selection.
3. Land LumenOS writers/readers together behind `--installer-format 2`; default remains 1 until the reviewed switch. Format 2 requires a full fresh A/B candidate, not `--without-slot` or the currently unsupported derived-image installer mode. Keep all existing schema-1 readers/writers for old artifacts.
4. Produce a separate new canary tag and regenerate metadata twice from frozen source; compare exact bytes. Verify the signed statement, full archive inventory, five flat pins and unchanged OS channel slot binding before publication. No existing release/tag or descriptor gets rewritten to migrate it.
5. Publish a draft complete set, upload archive and all five files plus descriptor/record, installer statement/signature, optional OS channel/signature and informational slot descriptor; read back **every** asset before making the release public. A missing/tampered flat asset blocks publication. Installer discovery must not offer an incomplete set.
6. Freeze the canonical descriptor embedded in the signature. Do not rewrite its `published` field after signing as today's script does; any publication receipt is a separate non-authoritative record. Signed bytes and the published frozen descriptor must agree. Signing an OS channel alone does not satisfy installer trust.
7. Run the new installer end to end on the canary, including independent root admission and format-1 regression. Only then make format 2 the future candidate default. Retain all old pinned format-1 releases, and retain format-1 reader support. Publishing an additional legacy tar for every future release defeats the saving and is not required once this compatibility sequence is accepted.

The Mirror's existing OS updater continues to consume its signed channel and full flat slot files without knowing the installer format. This migration has no prerequisite relationship to delta implementation; neither should hold the other hostage.

## Concrete file and test plan

| Repository/files | Required change and review evidence |
| --- | --- |
| LumenOS `scripts/build-system.sh`, `scripts/package-system.py` | Explicit installer format passed with validated repository/tag before bundle creation; format-2 exact inventory contains external metadata/receipt/tools and no embedded slot payload. Default format-1 output remains unchanged. |
| LumenOS `scripts/package-download.py`, `image/make-candidate.py` | Strict two-schema export/bind; authenticate flat sources directly against build/slot/receipt, not by re-extracting nonexistent members. External metadata generated from validated build inputs; deterministic size/hash/inventory checks. |
| LumenOS `scripts/make-os-channel.py`, `image/prepare-os-release.py` | Candidate source enum resolves archive-authenticated external pins, then rehashes all flat files. Both formats produce the same slot/channel semantics. Bare `--slot` remains an explicit development path, not a release bypass. |
| LumenOS `image/make-release-statement.py` and installer signing wrapper | Strict schema-2 descriptor/manifest/external cross-checks; canonical statement; same namespace/principal, no new trust root. Add an offline sign/verify gate that binds the frozen statement to this candidate before publish. |
| LumenOS `image/publish-candidate.sh` | Complete explicit asset inventory, frozen descriptor, draft/upload/readback before public visibility, flat byte comparisons and statement verification; no post-sign descriptor mutation. Exercise publication with fake gh/HTTP only. |
| LumenOS tests `test_system_build`, `test_make_candidate`, `test_release_statement`, `test_os_channel`, `test_release_slot` | Small deterministic fixtures for both formats, exact inventory and mismatch matrix; retain all format-1 fixtures and derived/without-slot refusals. New publication-contract suite must enumerate/read back every output and catch omissions. |
| lemonshatter `device-core/src/{release_descriptor,release_statement,release_signature,verified_release,ab1_release}.rs` | Versioned strict parse and typed source enum; authenticated unsupported-format classification; independent external metadata/profile reconstruction; finite compiled protocol table. No deserializable verifier/authority bypass. |
| lemonshatter `installer/{releases,ab_release,ab_compose,cli}.py`, new fixed external-asset transport module | Separate archive/cache closure; strict transport budgets and five-file streaming, then existing freeze custody. Source paths remain data; installed code only. Update helper IPC exact schemas explicitly, not optional arbitrary file maps. |
| lemonshatter `src-tauri/src/prepared_artifacts/{ab1,preflight}.rs`, `native-controller/src/artifact_courier/ab1.rs` and release/profile commitments | Copy metadata and external bytes into distinct courier roots, independently reopen/hash/retain all sources. Capacity includes the new cache/courier peak. Existing native target/backup/lifetime rules unchanged. |
| lemonshatter `tests/workflow/test_{releases,ab_release,ab_compose,ab_slot_inputs}.py`, Rust release/profile/courier/preflight tests, packaging tests | Format-2 happy path plus format-1 legacy, signature/compatibility classification, cache races, held-source mutation and exact courier/native rejection tests. Packaging contains every supported installed closure and no network-fetched executable. |

Required negative matrix before any format-2 release:

- Unknown/mixed schema or minimum format; wrong kind/layout; extra/duplicate JSON fields; wrong metadata hash/length; missing external metadata; both external and embedded slot sets; extra archive member; rewritten/fabricated archive manifest; flat entries falsely appended to it.
- Wrong repository/tag/version/source/kernel in any copy; `latest`; arbitrary URL/path/asset; cross-release receipt/slot; mismatched signed statement/descriptor/external/slot/receipt rows; unsupported tool protocol; attempted bundle executable substitution.
- Missing one flat file; bytes beyond the pin; short/changed/aliased file; symlink/hardlink/private-directory violation; wrong HTTP status/redirect/encoding; stale cache receipt; cancellation, deadline, disk-full and crash during each file's copy/fsync/rename. No complete closure or producer spawn on failure.
- Mutate source after download, after Python freeze and after GUI courier publication: retained copies must remain valid or native must refuse. Independently force the helper's admission flags true and show native still refuses altered external bytes. Do not replace signature/verifier/native context in the end-to-end tests.
- Lost publisher upload/readback, unpublished draft and descriptor mutation after signing; every asset must be present and verified before visibility. A fake server that returns the wrong flat while the tar is valid must stop both publisher admission and new installer admission.
- Old format-1 release through the new installer; new format-2 release through old parsers (safe refusal), bridge installer (clear upgrade where unsupported) and new application/root consumer. Test unknown format 3 separately.
- Real-image/factory gates remain distinct: a format-only host fixture does not qualify U-Boot, A/B, per-unit firmware, first-boot settings or the device writer. No such qualification is claimed by this design.
