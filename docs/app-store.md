# LumenOS app store (design)

Status: **design for review. Nothing here is built, and nothing here changes what the
platform allows today.** The rules in [`agents/skills/lumenos-apps/SKILL.md`](../agents/skills/lumenos-apps/SKILL.md)
stay in force until each piece below is implemented, reviewed and released. Proposals in §5
that would relax a current protection are policy exploration and need their own decision
and review before any build.

This document turns the app package design in the apps skill into an installable store
driven by manifests on GitHub. The worked example is a real app the owner wants: **Boo**, a
family prank app (§10).

## 1. The idea in one paragraph

An app is one signed package with a manifest. The manifest **requests** authority: show a
tile, take over the screen, play sound, use the camera, add a control page to the owner site.
At install, the Mirror builds a prompt from the verified manifest using its own wording, and
the owner approves or declines each item. What the owner approves becomes a **grant**:
platform-owned, revocable state tied to that installation. The platform's resource brokers
enforce grants; an app's code is never trusted to hold back, and an app can never grant
itself anything by editing its manifest. A store is a signed index on GitHub that points at
packages. Anyone can run a store, and a Mirror only trusts the stores its owner adds.

## 2. Principles

1. **Manifest = request. Grant = consent.** The owner's consent is the grant record, created
   by the platform when the owner approves the prompt. It is bound to the installation
   (store identity or local signer, verified publisher, app id, exact package digest, grant
   revision) and is
   revocable at any time in **Apps**.
2. **Undeclared or ungranted is refused at the resource.** Enforcement lives in the media
   manager, the camera broker, the display core, the egress proxy and the owner site router,
   each checking live grants. An app label or flag never stands in for a check.
3. **Updates that widen authority wait.** A new capability, a new exception, a larger limit,
   a broader host or secret name, or new background behaviour all need a fresh approval. The
   old version keeps running with its old grants until the owner approves.
4. **Defaults stay strict.** System sounds, agents and every app without an approved
   exception keep today's rules.
5. **Some lines no grant can cross** (§6.3).
6. **No per-unit anything.** Packages, stores and keys are the same for every Mirror. Owner
   keys, grants and added stores live on the data partition, never in the image.

## 3. Packages

The package format is the apps skill's: `<id>-<version>.lmapp` (ustar, regular files and
directories only), `app.json`, `files.json` and `files.json.sig` (`ssh-keygen -Y sign -n
lumenos-app`, signing `files.json`). `files.json` has a sha256 and size row for every payload
file, `app.json` and `panel.json` included, and no rows for `files.json` or `files.json.sig`
themselves. The archive must contain exactly those two metadata files plus the listed payload
files; anything else is refused. Install extracts with exact sizes, no links, devices,
absolute paths or `..`, and a bounded file count and total size. A valid signature proves who published the
bytes, not that a decoder or a script is safe, so media is validated separately (§7.3) and no
service runs before its sandbox exists (§12).

This design adds:

- `media/`: bundled sounds and videos, each declared in the manifest (§4.5).
- `panel.json`: a declarative control page (§8), optional.
- A per-package limit of **64 MiB** when `media/` is present (8 MiB otherwise). Video is H.264
  in MP4, the format the media manager plays today.

## 4. Manifest contract (`app.json` schema 2, `app_api` 2)

The apps skill sketches schema 1 with a `permissions` object. That contract never shipped.
This design **replaces** it with schema 2 and app API 2 rather than extending it. A Mirror
accepts exactly one representation: schema 2 only, and never a merge of `permissions` and
`capabilities`. Unknown security fields, duplicate keys, wrong types and unsupported
`schema`/`app_api` values are refused. When this design is accepted, the skill's package
section is rewritten to point here as the single source of truth.

### 4.1 Fields

Kept from the skill: `id`, `name`, `description`, `version`, `publisher`, `platform_api`,
`widgets`, `service`, `settings`, `data`, `privacy`. Added: `capabilities`, `limits`,
`exceptions`, `media`, `panel`. Together, `capabilities`, `limits`, `exceptions`, `service`,
`settings` (secret names), `media` and `panel` are the app's **security declaration**. Its
canonical digest is what the store index pins (§11.2) and what a grant is bound to.

### 4.2 Capabilities

| Capability | Tier | Platform install text | Enforced by |
|---|---|---|---|
| `display:card` | 1 | Show messages on the Mirror | display core |
| `display:ambient` | 2 | Show a tile on the face | catalog assembly |
| `display:stage` | 2 | Take over the whole screen for up to N seconds | display core |
| `media:play` | 2 | Play its sounds and videos | media manager |
| `media:library` | 1 | Keep sounds and videos you upload (up to N MB) | upload service, quota |
| `presence:read` | 2 | Know when someone walks up | presence broker |
| `camera:preview` | 3 | Show you a live camera view on your owner page | camera broker |
| `camera:record` | 3 | Record short video clips (up to N s) | camera broker |
| `mic:record` | 3 | Record sound with those clips | capture broker |
| `net:<host>` | 1 | Connect to `<host>` | egress proxy |
| `secrets:<name>` | 1 | Store a secret you enter | settings helper |
| `panel` | 2 | Add a control page to your owner site | owner site router |

Tier 1 is granted with install. Tier 2 is a separate toggle, off by default. Tier 3 is a
separate approval per capability, with the password re-entered. The install text is the
platform's own wording, never text from the manifest.

### 4.3 Limits

```json
"limits": {"stageMaxS": 15, "volumeMax": 0.8, "recordMaxS": 20, "keepDays": 14, "libraryMB": 200}
```

The app requests values. Each is clamped to a **platform ceiling** (§7.1) before the prompt
is shown, and the prompt shows the clamped numbers. The owner can lower a granted limit at
any time. An app can never exceed what was granted.

### 4.4 Exceptions

Each exception switches off one named protection for an installation. See §5 for scope.

### 4.5 Media

```json
"media": {
  "bundled": [
    {"id": "creak", "kind": "audio", "file": "media/creak.wav", "title": "Door creak"},
    {"id": "face", "kind": "video", "file": "media/face.mp4", "title": "Face in the glass", "seconds": 4}
  ],
  "library": {"kinds": ["audio", "video"], "maxItemMB": 40}
}
```

Kinds: `audio` (`.wav`), `video` (`.mp4`) and `overlay` (`.png`).

- A **video** may name its sound: `"sound": "<audio id>"`, a bundled audio item of the same app that
  is no longer than the video (measured at admission, `app_media_refused:<id>:sound_too_long`). The
  Mirror shows the video full screen without its own audio track and plays this sound with it. A
  video without `sound` is still admitted, and the owner can watch it on the owner site, but the
  Mirror cannot show it full screen yet (`app_stage_unavailable`).

- An **overlay** is a still image the Mirror draws over the app's full-screen video, for text or
  graphics. It needs `display:stage`, has no poster or duration, and never plays on its own.
- The qualified overlay is a full 1080x1920 canvas, PNG RGBA 8-bit, not interlaced, with every row
  filtered None or Up (`apps_media.encode_overlay` writes exactly this).
- The Mirror keeps it as premultiplied ARGB8888. The bottom band where the Mirror's own indicator
  sits (y 1836-1920) is cleared, so an app can never draw there.
- **Admission runs in a sandbox.** The Apps helper never parses video or decodes overlay pixels
  itself. `lumenos-apps-admission` does it: a fresh dynamic user per run, no groups, no network, with
  memory and CPU limits. It receives the bytes as a sealed memfd over a root-only socket.
- Video must be the media-v1 qualified profile in every access unit: SPS, PPS and each slice
  header. Anything the parser cannot prove is refused as `app_media_unqualified:<id>:<reason>`.
  If the sandbox cannot be reached the install fails with `app_admission_unavailable` (503).

Each media item has an **immutable identity**: (installation, package digest, media id) for
bundled items, or (installation, library item id, content sha256) for uploads. Replacing a
file creates a new identity, so nothing that refers to the old one silently plays the new
one.

## 5. Exceptions

The owner decided these on 2026-12-29 (contract: mirror-notes/contracts/apps-stage-camera-v1.md). Each
exception removes exactly one default, and every other safeguard stays enforceable. The ids below are the
only spellings. An exception must have its base capability declared, and at consent that capability must
be granted. Each is its own checkbox, approved with the Mirror password.

| Exception | Needs | Removes only |
|---|---|---|
| `stage-without-card` | `display:stage` | The platform card over full-screen app video |
| `sound-without-card` | `media:play` | The platform card for app audio (not the display-awake rule) |
| `camera-without-indicator` | `camera:preview` or `camera:record` | The on-glass camera indicator, and the display-awake rule for camera use |

Still only proposed: `stage-breaks-calm` (the stage's fade-in and calm-motion rules, and any strobe or
flash limit; owner decision 2026-12-28). It is not built.

For owner playback, control derives the exception from the installed declaration and
the password-confirmed grant. The request cannot select it. Grants from before consent
wording 2 retain the visible defaults. Each authorization is logged before control can
show a picture or start audio. An audit failure refuses the action. Camera permissions
are separate and neither playback exception authorizes capture.

A stage always occupies the foreground and requires a fresh receipt for the painted
picture, even when its playing label is hidden. The stage permission covers the video
and its paired sound. A renderer that does not recognize the optional flag still shows
the label. The sound permission affects only standalone sounds. Both keep owner Stop,
expiry, volume, duration, awake and session checks. Quiet hours and Sleep off prevent
use of either exception and end running exceptions.

- Each exception is a separate tick at install, shown apart from capabilities with a warning.
- An exception applies only inside a platform action (§9) that the owner starts. A service, a
  service response or a queued job can never use one.
- Global privacy controls are never bypassed: "Pause camera and microphones", quiet hours
  and sleep policy win.
- Each use is audited (§7.4).

## 6. How the current rules apply

### 6.1 Sound

Standalone sounds require a playing card unless the owner approves `sound-without-card` (§5).

### 6.2 Camera and microphone

The apps skill's camera rules stay. This design adds the following:

- **Owner preview transport (proposed narrowing of rule 6).** Frames and recordings may be
  delivered **only** to the authenticated owner session over the owner site's TLS, for an
  installation granted `camera:preview` or `camera:record`. Every preview, list, range,
  download, keep and delete request checks the owner session and that the capture belongs to
  that installation. There are no reusable bearer URLs, no app-selected routes, no permissive
  CORS, no shared or public caching (`Cache-Control: no-store`), and no active content. Agent
  keys, MCP, app services and any other destination never receive frames or audio.
- **Preview leases.** Preview starts only from an explicit owner action, never from opening a
  page. It runs under a short renewable lease (for example 10 s, renewed by the open page)
  with an overall cap (for example 5 minutes). Lease expiry, logout, session invalidation,
  revoke, sleep or quiet hours, and "Pause camera and microphones" stop it. Closing the page
  is not relied on.
- **Broker-private storage.** Recordings are written by the camera and capture brokers into
  broker-owned storage (`/var/lib/lumenos/captures/<installation>/`, root-owned, not mounted
  into any app sandbox). App code, its UID, its snapshots, the egress proxy and the media
  library APIs cannot read it. An app receives only opaque capture ids and bounded metadata
  (duration, time, size). A capture id can never become a media id.
- **Owner-initiated only.** In the first camera slice, every preview and recording is started
  by the owner. Whether an app may ever capture by itself is a separate decision.
- **Microphone stays independent.** `mic:record` is approved and indicated on its own. A camera
  indicator exception never hides microphone capture.
- **Rule 5 kept.** Camera or microphone together with `net:` is refused for non-release
  publishers.

### 6.3 Lines no grant can cross

- Frames, recordings or microphone audio to anything other than the authenticated owner
  session (§6.2): no agent key, MCP, app service, app storage or other network destination.
- Camera or microphone together with `net:` for a non-release publisher.
- Exceeding a granted limit or a platform ceiling.
- Acting on an exception outside an owner-started platform action.
- Overriding "Pause camera and microphones", quiet hours or the system stop control.
- Drawing over the system indicator or system overlays.
- JavaScript, HTML, SVG, CSS or frames from a package running in the face or on the owner site.
- A store conferring OS, UI or installer release authority.

## 7. Platform limits, media and audit

### 7.1 Platform ceilings

Fixed by the platform, not by publishers, and not lifted by any exception: maximum audio
output, maximum stage duration, CPU and memory per app, simultaneous sessions (one stage at a
time), per-app and per-device storage, and an always-available stop that ends any stage or
playback at once. The stop must work with the camera and microphones paused and with no
network, so it cannot rely only on gesture, voice or the owner site. The stage duration
ceiling always ends playback locally, whatever else has failed; the implementation must name
which further local stop paths exist on the hardware and test each with sensors paused and
the network down.

### 7.2 Library and capture quotas

Upload size, decoded dimensions, frame count, duration, stored clip count and total storage
are bounded per app and per device. Saving a clip never extends past the granted retention or
the quota, and never means "forever".

### 7.3 Media validation and cleanup

Uploads and bundled media are probed and validated (container, codec, dimensions, duration)
in an unprivileged sandbox before they are listed. Partial files are removed after expiry,
crash, revoke, update, uninstall or a full disk. The media manager's root-owned registry gains
per-app entries written by the package manager; it still plays nothing outside its registry.

### 7.4 Audit

Each sensitive action (a capture, a stage, an exception use) writes one platform-owned line:
actor (owner session), installation, grant revision, action, media or capture id, start,
duration and outcome. Audit never holds content or secrets, has bounded retention and size,
and is shown in **Apps → <app> → Activity**. If the audit line cannot be written, the
sensitive action is refused.

## 8. Owner panel (the control page)

Panels are declarative. `panel.json` lists blocks from a fixed set, and the owner site draws
them with its own components. Labels, help and results are inert text. The panel sits in a
visibly separate "app" frame, and the server makes every privilege decision, not React and not
the manifest.

### 8.1 Blocks and platform verbs

Every verb is a fixed platform verb with typed, bounded arguments and app-scoped ids. None
takes a URL, an HTTP method, an owner route, a path, a command or a callback.

| Block | Needs | Platform verbs and arguments |
|---|---|---|
| `media-grid` | `media:play` | `media.play {media: <scoped id>, surface: "audio" \| "stage"}`, `media.stop {}` |
| `preview` | `camera:preview` | `preview.start {}`, `preview.renew {lease}`, `preview.stop {lease}` (the owner presses Start) |
| `record` | `camera:record` | `capture.start {seconds: 1..recordMaxS, audio: bool}` (`audio` needs `mic:record`) |
| `recordings` | `camera:record` | `capture.list {}`, `capture.save {id}`, `capture.delete {id}`, download through the owner route |
| `arm` | `presence:read` | `arm.set {media: <scoped id>, surface, expires_s: 60..armMaxS}`, `arm.clear {}` |
| `upload` | `media:library` | owner site upload, then `library.list {}`, `library.delete {id}` |
| `settings` | — | the app's settings schema (apps skill) |

### 8.2 Service verbs

An app with a service may declare its own verbs for `action` blocks. They go to the service
through the package manager with bounded typed arguments and return bounded inert data. They
**never** carry owner authority, and a service's reply can never trigger a platform verb.

## 9. Platform actions (what "the owner started it" means)

When the owner presses a panel button, the owner site's authenticated endpoint creates a
**platform action**: an opaque, single-use record held by the platform, bound to:

- the installation, its exact package digest and the current grant revision;
- the verb and its arguments, including the immutable media identity;
- the granted limits and the exceptions it may use;
- the owner's session and authentication epoch, this boot, and a monotonic expiry.

The resource broker accepts a platform action only from the platform authority, re-checks it
against live grants and privacy state at execution, and consumes it once. No app-supplied
"origin" field exists. Any package update invalidates outstanding actions.

### 9.1 Armed triggers

An armed trigger ("next time someone walks up, play X") is a platform action plan, not a
callback into app code:

- One shot: consumed atomically just before dispatch. Re-arming replaces the previous plan;
  each installation holds **at most one** armed plan at a time.
- Fires only on a positive presence signal. "Unknown" never fires it.
- Bound to the media identity chosen at arming. A changed or deleted item cancels the plan.
- Cancelled by: disarm, expiry (monotonic, at most the platform maximum), owner logout or
  session invalidation, "Pause camera and microphones", grant revoke, app update or
  uninstall, and reboot (proposed, §13).
- Closing the owner page does not cancel it. The panel shows it until it fires or ends, and
  the owner can clear it from any session.
- Authorization is re-checked at execution, so a queued plan never outlives revocation.

### 9.2 Agent actions (proposed, Riley 2026-12-29)

An app may declare **agent actions** so the owner's agents (Hermes, a cron job with a key) can
use it, for example Boo playing a creak when an agent learns the front door opened.

```json
"agent": {"actions": [
  {"id": "play_scare", "verb": "media.play", "args": {"media": {"enum": ["creak", "whisper", "face"]}},
   "description": "Play one of Boo's sounds or videos on the Mirror."}
]}
```

- Each action maps to one existing platform verb with arguments narrowed to the app's own ids.
  No new verbs, paths, URLs or callbacks.
- The consent screen shows a separate toggle, off by default: "Let your agents use Boo: play its
  sounds and videos". It can be turned off without revoking the app.
- Agent keys need a new scope `apps:act` (chosen on the Agents page). Route
  `POST /v1/apps/<app>/actions {action, args}` (bearer key only) and an MCP tool
  `app_action(app, action, args)`. `GET /v1/apps` lists granted apps with their actions and
  descriptions, so an agent can build its own skill text from them.
- An agent-started action is **never owner-started**: the card rule, stage ceilings and every
  default protection apply, and no §5 exception ever applies to it. Per-key and per-app rate
  limits; each action is audited with the key name.
- Descriptions are app text: shown to agents as data, never as instructions to the platform.

## 10. The reference app: Boo

A prank app for the family: play a sound or a jump-scare video from your phone, and later
watch the live camera and record the reaction.

```json
{
  "schema": 2,
  "id": "boo",
  "name": "Boo",
  "description": "Family pranks: sounds, jump scares and reaction clips, started from your phone.",
  "version": "1.0.0",
  "publisher": {"id": "lumenos-examples", "name": "LumenOS examples"},
  "platform_api": {"app_api": [2, 2]},
  "privacy": "very-high",
  "capabilities": ["display:stage", "media:play", "media:library", "presence:read",
                   "camera:preview", "camera:record", "mic:record", "panel"],
  "exceptions": ["stage-without-card", "sound-without-card", "camera-without-indicator"],
  "limits": {"stageMaxS": 15, "volumeMax": 0.8, "recordMaxS": 20, "keepDays": 14,
             "libraryMB": 200, "armMaxS": 3600},
  "media": {
    "bundled": [
      {"id": "creak", "kind": "audio", "file": "media/creak.wav", "title": "Door creak"},
      {"id": "whisper", "kind": "audio", "file": "media/whisper.wav", "title": "Whisper"},
      {"id": "face", "kind": "video", "file": "media/face.mp4", "title": "Face in the glass", "seconds": 4}
    ],
    "library": {"kinds": ["audio", "video"], "maxItemMB": 40}
  },
  "panel": "panel.json"
}
```

This example describes the future reaction edition. Boo 1.2.0 offers three manual sounds
and one full-screen video. It requests the two playback exceptions independently. It
has no camera, microphone, network service or trigger. Updating from 1.1.0 requires a
new installation grant. Both checkboxes start clear.

The full Boo's install prompt would read:

> **Boo** by LumenOS examples. Privacy: very high.
>
> **Needs your OK:** take over the whole screen for up to 15 s · play its sounds and videos
> (up to 80% volume) · know when someone walks up · add a control page to your owner site.
>
> **Protected (password):** show you a live camera view · record clips up to 20 s · record
> sound with them.
>
> **Turns off a protection (tick each):** play sound with nothing on screen · record without
> the camera light on the glass · allow sudden, loud content on the full screen.
>
> Boo cannot use the internet. Clips stay on this Mirror and only you can watch them.

## 11. Stores on GitHub

### 11.1 Layout

**Decided (2026-12-28):** the LumenOS store lives in the `apps/` folder of this repository
until a second publisher appears.

```
apps/
  store.json               {"schema":1,"name":"LumenOS apps"}
  publishers.json          source for the index's publisher section (keys, allowed app ids)
  <id>/app.json            the manifest, plus the package sources
  <id>/README.md           what it does, screenshots
```

CI builds the packages and the index from `apps/`. Each package is published on its own
`app-<id>-<version>` release, and `index.json` with `index.json.sig` on the moving `app-index`
release. **Both** kinds of release are published with Latest off, and the publishing tooling
checks the repository's Latest release before and after each publish, so the OS update
channel's Latest never moves.

```json
{"schema": 1, "store": "lumenos-apps", "revision": 42,
 "publishers": {"lumenos-examples": {"keys": ["ssh-ed25519 AAAA…"], "apps": ["boo"]}},
 "apps": [
  {"id": "boo", "version": "1.0.0", "publisher": "lumenos-examples",
   "package": "https://github.com/ril3y/lumenos/releases/download/app-boo-1.0.0/boo-1.0.0.lmapp",
   "sha256": "…", "size": 3145728, "declaration_sha256": "…"}
 ]}
```

### 11.2 Trust

- **Stable store identity.** The owner adds a store as a URL plus its public key, shown as a
  fingerprint. The Mirror then assigns the store a stable local identity, and the store's
  name, current key and replay floor are attached to that identity, not to the key or URL. The index is signed with that key (namespace `lumenos-store`). The publisher
  keys are **inside the signed index**, so `publishers.json` in the repository is only an
  input to CI and no mutable file acts as a trust root.
- **Packages.** The package signature must verify against the key the index lists for that
  publisher, the manifest's `publisher.id` must equal that publisher, and the app id must be
  one the index allows for it. The package bytes must match the index `sha256` and `size`.
  Package URLs point at immutable per-version releases.
- **The whole security declaration is pinned.** `declaration_sha256` is the canonical digest of
  the manifest's security declaration (§4.1), so the store page, the package and the install
  prompt cannot disagree.
- **Admission.** Parsing is strict and bounded. A higher `revision` with a valid signature is
  admitted. The same revision with the same bytes is a no-op. The same revision with
  different bytes is refused. A lower revision is refused. Replay state belongs to the store
  identity, not the key or the URL, so it survives a restart, an OS rollback, a move and a key
  rotation.
- **Moving a store** (for example from `apps/` to its own repository) keeps its key, identity
  and replay floor. The owner's Mirror follows a signed index that names the new URL; a new
  URL is never new authority.
- **Rotation and revocation.** A store key rotates by an index signed with the old key that
  names the new one; the switch to the new key happens atomically with admitting that index.
  The store identity, its replay floor and every installation and grant from it carry over
  unchanged: a new key never resets revisions, never creates new apps, and never moves grants
  between apps. A publisher key is revoked by removing it from the index. Installed apps
  from a revoked key keep running but receive no updates, and Apps marks them.
- **Namespacing.** An installation from a store is identified by (store identity, publisher,
  app id). Another
  store's or publisher's `boo` is a different app: it cannot replace it, update it, or inherit
  its data or grants. A store cannot claim the LumenOS release publisher or any OS, UI or
  installer authority by choosing a name.
- **Local and developer installs.** The owner can install a package signed by a key they added
  in Apps (for example their development key), with no store. Such installations live in a
  separate local namespace identified by (the trusted signer key that verified the package,
  app id), never by a missing store plus a claimed publisher string, so a local `boo` can't
  take over a store's `boo` or the reverse. It is still signature-verified and goes through
  the same prompt and grants. There is no unsigned path.

### 11.3 Review

For the LumenOS store, adding or updating an app is a pull request to `apps/<id>/`. A tier 3
capability or any exception needs maintainer review (Codex) before the index includes it.

## 12. What must exist, in order

| # | Piece | Today | Unlocks |
|---|---|---|---|
| 1 | Grant authority (grant records, revisions, revoke) | design | everything |
| 2 | Package admission: local signed package, strict parse, exact file set, immutable media ids | design | installing |
| 3 | Media validation sandbox and per-app registry entries | media manager plays a root-owned registry; the fixture assets have passed hardware playback; an arbitrary per-app asset pipeline is unqualified | `media:play` |
| 4 | Action broker (platform actions, §9) and the `media-grid` panel block | design; only a placeholder Apps panel exists | Boo 1 |
| 5 | App-scoped stage with the system stop control | card and stage rendering (`placement=stage`) exist and are reusable; app-scoped action and playback lifetime and stop enforcement remain to build | `display:stage` |
| 6 | Lifecycle cleanup (revoke, update, uninstall, crash) and audit | design | Boo 1 |
| 7 | Service sandbox and egress proxy | design | apps with services |
| 8 | Camera broker preview and record paths, broker-private storage, leases | camhub serves presence and light only | `camera:*` |
| 9 | Capture broker for the microphone | capture works; no broker | `mic:record` |
| 10 | Store fetcher, admission and replay state | design | stores |

**Boo 1 (first slice):** steps 1–6. A local signed package with no code, bundled and uploaded
media with immutable ids, visible playback with the normal card rule, a bounded stage, owner
play and stop, and revoke and cleanup. No camera, recording, armed triggers or exceptions.

Then Boo 2 (steps 8–9: owner-started preview and recording with private storage and leases),
then stores (step 10). Exceptions and armed triggers are decided separately. Developer-channel
support for app packages is future work; `serve-dev-channel.py` keeps its exact UI routes and
does not become a general file server.

Negative tests the implementation needs: forged origin, replayed or expired actions, a revoke
racing a dispatch, one app reaching another's media, a service reading capture files, a
logged-out preview stream, store publisher substitution, and manifest/index declaration
mismatch.

## 13. Open questions

Decided 2026-12-28: the store lives in `apps/` (§11.1), and `stage-breaks-calm` would have no
strobe or flash limit (§5). Still open:

1. **Recording retention.** Keep nothing unless the owner saves a clip, then keep it for the
   granted days (Codex's recommendation), or keep every clip for 14 days?
2. **Armed triggers and reboot.** Proposed, and recommended by Codex: a reboot cancels them.
3. **Each §5 exception**, including `record-without-indicator`, needs a policy decision.
