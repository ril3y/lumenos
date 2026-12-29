# LumenOS developer channels — v1 design draft

Status: accepted engineering direction; phased implementation contract. Policy, transport, replay and updater staging are implemented and under review. Owner settings and the usable development loop are still being integrated; nothing is enabled or deployed. Current 0.6.1, forced-failure 0.6.2 and healthy-successor 0.6.3 artifacts stay unchanged. The interim automatic-update override is dropped per Riley's decision. The OTA update/rollback train has passed; it does not qualify this new feature.

## Scope and defaults

The owner site gains a Developer section. Developer mode is Off on new installs and migration from versions without this feature. OS and UI each have an optional developer channel URL and scoped developer signing keys. An unconfigured component continues to use its configured stable channel. The official stable channel remains the default; forks can have their own stable channel configuration.

Developer mode is independent of automatic installs. OS_AUTO_INSTALL and UI_AUTO_INSTALL remain separate, default Off switches. Turning developer mode on, changing a developer URL/key, or returning to stable resets automatic-install consent for the affected component to Off. An owner must explicitly opt in again for that source. Scheduled checks continue, and authenticated manual Install remains available.

The page shows Developer channel plus the affected components while development selection is enabled. If mode is turned off while a dev build remains installed, show Dev build installed / stable channel selected until a suitable stable version replaces it. Never hide the installed build's origin.

## Authentication and settings custody

Only the authenticated owner endpoint can change this policy. Reuse the existing fixed root-helper boundary and update mutation lock; do not expose shell commands, arbitrary file paths or arbitrary systemd units.

Proposed private policy file: /etc/lumenos/developer.json, root-owned 0600, strict schema 1, bounded to 16 KiB, duplicate keys and unknown fields refused. The exact path can be revised before implementation. It holds enabled state, a root-managed revision, and per-component URL, transport selection and scoped public keys. Public keys are not secret; private signing keys never go to the Mirror.

Phase-1 data shape is `{schema:1, enabled:bool, revision:positive_integer, components:{ui:null|endpoint, os:null|endpoint}}`. An endpoint is exactly `{url, key, ca:{pem, sha256}}`: a canonical HTTPS channel URL, one plain ed25519 public key, and one actual CA certificate with its measured DER SHA-256. HTTPS is the only transport, so there is no transport switch in this first schema. The root setter owns revision increments; a caller never chooses its stored revision. Missing settings select Off; malformed existing settings refuse rather than falling back. Disabled settings retain strict structure, bounds, key-wire encoding and certificate digest checks. Stable-only selection does not instantiate dormant TLS trust or impose the current stable-key reservation on unused keys; every settings save still performs full credential validation.

The setter validates the complete request before mutation and uses a held no-follow owned directory, exclusive private temporary file, fsync, atomic replacement and directory sync. It preserves unrelated stable settings. Return the effective root-computed policy; the browser never guesses that a save succeeded.

Mode, URL and key changes are refused with a clear busy reason while a component update or A/B trial is pending in the first implementation. Do not announce Off before it is effective. Each job binds the policy revision, component, URL, signer and raw metadata digest; recheck the revision before staging/arming. Queued offers and cached available-version views are invalidated on policy change. Keep audit history, anti-replay floors and bad_versions.

## Signing roles

Keep stable roles exactly separate: OS uses lumenos-os-update, UI uses lumenos-update and their configured stable trust. Do not give the developer key either stable role, and do not add it to the packaged stable allowed_signers file.

Proposed development identity is lumenos-development. Development namespaces are lumenos-os-update-dev and lumenos-update-dev. Store owner-added ed25519 public keys with explicit OS/UI scope, compute/display their fingerprints in the root helper, and build an exact per-operation allowed-signers input. Reject key options, certificates, duplicate keys, malformed wire encodings and an attempt to use the official release key as the dev key. Start with one scoped key per component in the MVP; Phase 2 may expand management up to eight keys without removing a strict bound.

Developer keys are effective only when developer mode and the corresponding component override are enabled. Disabling mode immediately removes them from effective verification after the busy gate clears; dormant public-key preferences may remain stored, but must never be consulted by a stable verification path. Effective trust and UI state must make this distinction explicit.

Stable versions require stable signatures even when developer mode is On. A configured HTTPS developer server may mirror a stable release only with its valid stable signature; the optional HTTP extension never carries stable-role metadata. A dev key may sign only a dev channel/version for its scoped component; it cannot label its output a stable or hardware-qualified release. Developer-mode selection must not introduce an official-only fallback after malformed developer configuration, nor a dev-key fallback after stable signature failure. Report the actual error.

Signatures are mandatory for every mode and transport. The official private release key stays off build machines. Developer signing uses a separate owner/build-machine key, never a key placed in the served directory or repository.

## Local transport recommendation

Default: HTTPS with normal hostname verification and either system CAs or an explicitly owner-approved private CA limited to the configured developer origin. Do not change the system-wide CA store. A helper can generate a local CA/server certificate and show the public CA fingerprint for the owner to verify/import. This is simpler to audit than a global TLS-verification bypass. A leaf-certificate pin could be a later explicit transport option, not an implicit self-signed fallback.

Recommendation for the first shipped cut: HTTPS plus owner-approved private CA; defer HTTP until its complete constraints and tests are ready. For a later low-friction LAN option, allow explicit unencrypted transport only in developer mode. That optional profile is: numeric IPv4 literals in exactly 10/8, 172.16/12 or 192.168/16; explicit port, no DNS names, loopback, link-local, public addresses, userinfo, query or fragment. No environment proxies, redirects or scheme upgrades/downgrades behind the owner's selection. All channel/signature/payload URLs must stay at the configured origin and normalized release-path prefix; signed metadata cannot expand that authority. No cookies, authorization headers or device settings are sent to the server. Use the same read/size/time bounds and exact hash checks as HTTPS. The owner page labels HTTP as unencrypted, not as an unsigned image mode.

Private addressing is an addressing restriction, not proof of a trustworthy network. HTTP exposes public payloads and remains vulnerable to interference or stale metadata delivery even when forged payloads cannot pass signatures. If those transport/freshness bounds are not implemented together, ship HTTPS only first; never weaken the stable HTTPS fetcher globally.

RFC 1918 defines the three private IPv4 ranges; it does not authenticate a server: https://www.rfc-editor.org/info/rfc1918/ .

## Metadata and replay rules

Use a new explicitly versioned developer-channel contract with strict bounded parsing. It names component, dev channel role, exact dev version/tag, source identity, payload/slot byte counts and digests, and target kernel release/build identity. Preserve the current signed-manifest-to-slot-to-payload hash chain before extracting or executing anything.

Phase 1 requires a per-publisher/component metadata revision. Persist the highest accepted revision and its raw digest: older revisions refuse, equal revision with different bytes refuses. Preserve floors when developer mode is toggled or keys are disabled/re-enabled.

Phase 2 adds signed issued_at/expires_at with a documented bounded development validity period, configurable at build time with a security maximum. Expired metadata refuses, cache hits cannot extend expiration, and an incorrect clock gets an explicit correction-needed message rather than a bypass. Phase 1 does not claim to detect a server freezing the device at its last accepted metadata; HTTPS and revision floors do not establish freshness. Therefore Phase 1 is manual install only, and HTTP remains deferred until freshness and transport constraints ship together.

This uses update-security concepts, not a claim to implement TUF. Signatures alone do not establish freshness; TUF separately checks metadata versions and expiration against rollback/freeze attacks: https://theupdateframework.github.io/specification/latest/index.html .

A changed channel during separate body/signature downloads may cause a bounded refusal/retry; never accept a mixed pair. Serve payloads from immutable per-build paths and atomically publish the new channel pointer. Once a dev version is served, never reuse it for different bytes.

## Version and trust matrix

Dev versions are strict X.Y.Z-dev.YYYYMMDD.N, with a valid UTC date and a positive numeric sequence. Major/minor/patch and numeric prerelease identifiers use canonical decimal forms. Artifact, slot, channel and display names must all carry the dev identity. The date is not a substitute for the signed metadata revision.

The phase-1 UI developer channel keeps its existing schema-1 manifest/archive fields, sets `channel:"dev"`, and adds exactly `development:{schema:1, revision:positive_integer}`. The revision is bounded to the exact JSON-integer range, at most 9007199254740991. Stable-role channels must not carry this block, including a null block. Existing non-dev beta/prerelease versions remain subject to the stable signer role and their existing channel restrictions; a reserved dev-like version must match the strict developer shape.

Current parse_version already orders prereleases before their corresponding stable release, but current stable admission does not itself reject dev versions. Add an explicit channel-role gate before selection and mutation in both OS/UI updaters, builders and owner-helper validation.

| Effective selection | Stable signature + stable version | Scoped dev signature + dev version | Other combinations |
| --- | --- | --- | --- |
| Stable / developer Off | Accept subject to normal guards | Refuse | Refuse |
| Developer On for component | Accept with stable role over HTTPS, at its selected stable or developer origin | Accept via configured dev origin/role | Refuse |

Expected ordering: 0.6.3 < 0.6.4-dev.20261228.1 < 0.6.4-dev.20261228.2 < 0.6.4-dev.20261228.10 < 0.6.4. No unsigned path, force-downgrade switch or version reset is added.

When developer mode is turned Off on 0.6.4-dev while stable is still 0.6.3, stay on the installed dev build, show that a newer suitable stable release is awaited, and never install 0.6.3. Stable 0.6.4 or a later stable release is eligible normally. No promise that changing a channel immediately replaces the running build.

## A/B and update semantics

Keep active/inactive slot selection, per-byte payload verification, the shared mutation lock, trial counts, watchdog recovery, boot-ok health rules and bad_versions unchanged. A dev signature is not authority to touch GPT, bootloader or unrelated storage. A failed dev version stays bad after mode toggles. UI side-by-side install/health/rollback remains in place too.

Even Phase 1 must persist the accepted channel role, signer fingerprint, metadata digest/revision, source identity and exact installed version. Full audit browsing/presentation can follow in Phase 2; the minimum origin receipt and replay floor cannot be deferred. Installed history remains dev-origin after mode is disabled. Boot-ok evaluates the already-admitted trial and live health, not a newly fetched channel. Settings changes during a pending trial are refused rather than implicitly cancelling or blessing it.

Qualification is a separate signed, evidence-bound policy. Developer mode cannot set hardware_qualified true or remove the installed-dev badge. Stable qualification must name exact tested artifacts and its scope; test results never transfer automatically to a later dev build.

## Rollback into an older updater

The new automatic-install defaults must survive rollback into a pre-feature slot. Old .0/.1/.2/.3 updaters ignore new flags and their timer services call apply, so /etc flags alone cannot meet this guarantee.

The proper policy release needs a root-owned persistent compatibility dispatch for each scheduled component service. It must run a fixed read-only capability check: a policy-aware updater runs its guarded scheduled path; an older updater runs only check. Existing owner manual-install units remain separate. A fixed generated systemd drop-in can express this without depending on a new /usr-only wrapper that disappears during rollback. Exact content and generated-file ownership/identity must be reviewed; never overwrite an unrelated owner override or delete recursively.

This is a migration delivered with the proper feature, not the declined interim override on today's unit. Preserve explicit opt-in as a preference, but an old fallback image stays check-only until policy-aware code runs again. Test the dispatcher against the actual old argument parsers as well as the new code. No source/channel/mode change or rollback may restore implicit nightly apply.

## Build and serving tools

Add documented --dev paths to OS/UI release tooling. The tools choose the dev version/name, record clean source commit or an explicit dirty-source snapshot digest, build the ordinary artifacts, produce strict developer metadata, and sign with the scoped dev key/namespace. They refuse the official release key and refuse a stable-looking version in dev mode. No mutation of production key configuration or current test artifacts.

Provide a checked-in, runnable serve-dev-channel.py with explicit directory/bind/port and optional TLS certificate/key arguments. Run unprivileged. It serves only the generated public artifact inventory and channel/signature files, never directory listings, private keys, source configuration, CGI or arbitrary filesystem paths. Reject path escapes, symlink escapes and oversized requests. Bind only the explicitly selected address; do not silently expose every interface. The server is a transport, never a signer.

After one-time owner setup (mode, URL, scoped public key and private CA), the developer loop is `make dev-release COMPONENT=ui` followed by one owner-page `Install dev build` action. The make target builds, signs and atomically publishes into the configured served directory; the server is started by a documented helper command. That owner action re-checks the signed channel, shows/confirms the exact target identity and runs the ordinary authenticated manual installation flow. It never skips signature/role/revision checks or grants a background install. The setup helper prints the public CA fingerprint plus a copyable block or QR; the owner page shows the parsed fingerprint for comparison before trust is saved. Developer mode never toggles OS/UI automatic-install flags On.

Scope is the Mirror's OS/UI update clients. This does not grant unsigned or developer-selected executable-tool authority to lemonshatter's root installer. Its reviewed bundled host-tool protocol and separate release-trust rules remain intact.

## Required tests and staged delivery

1. Pure policy/version/strict-schema tests, including role/namespace/key/component cross-use and malformed configuration; absent mode/flags refuse developer or automatic mutation.
2. Transport tests for all URL classes, redirects, proxies, origin/path escapes, private CA/hostname errors, over-budget and truncated reads; HTTP is impossible outside the exact dev policy.
3. Real signature tests with separate throwaway stable/dev OS/UI keys, tampered bytes and replayed/equal-revision-different-body metadata in Phase 1. Add expired metadata and wrong-clock tests with Phase 2 freshness.
4. Authenticated setter, owner rejection, atomic failure, policy revision, busy/pending-trial and Off-with-current-dev tests. Existing stable keys and fork configuration remain unchanged.
5. File-backed OS trial success/failure/rollback/bad_versions and UI health rollback; Off automatic installs still check without payload/stage/reboot, manual Install works.
6. Build/server integration with a local server and no official key, including immutable version reuse refusal and no private-file serving.
7. Only after those gates: a separately approved physical dev update and rollback on the Mirror, followed by stable return at a non-downgrading version.

Implementation can split into pure developer policy/signing/schema, constrained transport/server/build tooling, then authenticated owner settings/UI and updater integration. Commit the contract before coupled edits. The automatic-update Off policy is a prerequisite, not an implicit consequence of developer mode.

## Delivery order and build-cache assessment

Current work stays first: healthy 0.6.3 review, forced-failure 0.6.2 rollback trial followed by the healthy successor, and tide-dot WPE verification. Developer channels are then the first feature priority, ahead of the wider backlog.

### Phase 1A: foundation plus usable UI development loop

Ship policy/version/role gates, one scoped developer key per component initially, authenticated settings, HTTPS/private-CA transport, manual install only, revision floors/equal-revision digest consistency, minimal installed-origin receipt, --dev tooling, and the bounded static server. Start with the UI component. Developer jobs and scheduled work cannot silently enable automatic installation; the minimum backend default-Off and old-slot check-only compatibility dispatch are part of this safety boundary. The complete automatic-update preference UI can follow.

The current UI updater installs www/lib under /opt/lumenos/ui and restarts face-related services. It does NOT replace the owner HTTPS site's files or its root backend under /usr/local/lib/lumenos-control. Therefore this usable UI loop needs one OS foundation release to deliver the Developer section, policy and trust/transport backend. Subsequent face/card/tide UI changes can iterate without rebuilding the OS. Do not silently widen the UI signer to overwrite owner-site/root-helper paths just to avoid that foundation release. Owner-site/backend iteration remains an OS path unless a separate signed component/role is explicitly designed and reviewed.

### Phase 1B: OS developer channel and measured incremental builds

Reuse the policy, signing, transport and server contracts, keeping OS A/B trials and rollback unchanged. Add explicit cache inputs and derivation receipts; do not silently reuse a directory merely because it exists.

Observed baseline: the current CT129 full OS runs take about an hour, and GitHub round trips take roughly 10–15 minutes (reported, not a Codex benchmark). A local channel removes the network round trip, not the image build. Source inspection shows:

| Stage | Existing behavior | Candidate reuse and invalidation |
| --- | --- | --- |
| Kernel sources | build-kernel.py fetches hash-locked archives into build/cache, then creates fresh source/obj directories | Source download cache already exists; add reviewed object/output reuse keyed by source lock, ordered patches, DTS/profile/config, toolchain, flags and build identity |
| Generic + A/B kernels | image mode builds both; slot mode still rebuilds the A/B kernel | Reuse exact verified kernel-dist when inputs are unchanged; changing only a service/face file must not force two kernel builds |
| Base userspace | image mode debootstraps a fresh root and installs pinned packages under emulation | Reuse a verified immutable base layer keyed by userspace lock, package selection, architecture, build flavor and staging recipe; invalidate on those inputs |
| OpenCV | installs locked binary wheels into a new venv, not a source OpenCV compilation | Cache the verified staged environment for identical wheel/runtime/ABI inputs; still revalidate package/venv receipts |
| Wake word | an external verified runtime-wheel cache already exists; models are pinned | Keep download reuse; cache the fully staged layer only when wheel/model/runtime recipe hashes match |
| Mesa, GC520, control dist | prepared/pinned inputs are checked before mutation; component staging is repeated | Reuse only exact validated component outputs with compiler/SDK/source provenance; never infer hardware qualification from a cache hit |
| Runtime OS overlay | derive-from-parent.py already edits a verified parent ext4 image for an allowlisted runtime layer | Use only for supported file-only changes, with explicit parent hash and derivation receipt; do not claim fresh-build provenance. Preserve modes/xattrs/ownership and recheck special modes/readback |
| Slot creation | build-release-slot/build-slot consume an image + A/B kernel and create fresh slot metadata/root.img | Rebuild/rehash the slot and its readback even when parent layers are cached; signatures bind the final output bytes |

A kernel-only work path already exists, but it is not an incremental object-cache guarantee. A small kernel edit/build-number change can benefit from retained verified objects and a relink; config, patch-order or toolchain changes may require substantial or full rebuild. Cache keys must include KBUILD_BUILD_VERSION because it changes the observable kernel identity.

Estimated targets to benchmark, NOT measured promises: static face UI build/package/sign should be seconds to a few minutes; verified runtime-overlay/slot-only work should aim for minutes rather than the full-hour path; a small warm kernel edit may take a few minutes but major invalidation can still cost tens of minutes or a full build. Capture per-stage timing, peak disk and CPU in the first benchmark before advertising savings. Do not claim a percentage reduction now.

Keep immutable cache entries with validated inventories and fresh exclusive output directories; never mutate a shared accepted dist in place. Cache poisoning/stale manifests and mode/xattr loss must turn tests red. Derivation support in a developer OS channel does not relax lemonshatter's current fresh-factory descriptor or executable-tool admission contract.

### Phase 2: freshness and polish

Add signed expiry/issued time and explicit boot-clock/NTP handling, fuller audit history UI, multiple-key management up to the documented bound, and only then any optional HTTP transport. Retain the Phase 1 minimum origin record and revision floors throughout. Roll out the broader auto-update UI, presence/UX/components/qualification/chime backlog through the resulting developer loop without pretending UI-only packages can update OS backend code.

### Current source checkpoint (not shipped)

The current implementation uses `/etc/lumenos/developer.json` and retains replay floors in `/var/lib/lumenos-update/developer-floors.json`. UI state and each staged OS slot retain the actual signer and raw metadata digest. Library loading compiles held image-source bytes and ignores adjacent bytecode caches.

`UI_AUTO_INSTALL` and `OS_AUTO_INSTALL` default to `0` when absent. An explicit `1` permits scheduled stable installs within the corresponding `UI_INSTALL_HOURS` or `OS_INSTALL_HOURS` (falling back to `INSTALL_HOURS`). Selecting a developer endpoint stays manual-only even if a configuration file says `1`. Manual owner installs remain separate.

The image-owned `update-dispatch` template persists a guard at `/etc/lumenos/update-dispatch` and two fixed scheduled-service drop-ins. Its own source and all targets are bounded, owned, no-follow regular files; unrelated existing contents refuse. New root-image dependencies require the migration before updater services and boot acceptance, but those dependencies live under `/usr/lib` so they disappear during rollback. The `/etc` guard remains: it sends policy-aware updaters `scheduled`, and legacy updaters `check`. Applying through the CLI also verifies the persistent guard before arming an update. Root helpers never change automatic-install consent during this migration.

Replay floors are keyed by `(component, signature namespace, actual signer fingerprint)`, never by an unsigned transport URL, CA or policy revision. Moving a publisher to another server retains its accepted revision floor. Each private HTTPS transfer has a 600-second overall deadline in the standalone updater main thread, including a peer that trickles headers or data; the existing per-operation socket timeout remains in force.
