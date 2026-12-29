# LumenOS app store (design)

Status: **design for review, 2026-12-28. Nothing here is built.** It turns the app package
design in [`agents/skills/lumenos-apps/SKILL.md`](../agents/skills/lumenos-apps/SKILL.md)
("The app package", "Permissions") into an installable store driven by manifests on GitHub.
It reuses the update trust model ([developer-channel-layout.md](developer-channel-layout.md)).
The worked example is a real app the owner wants: **Boo**, a family prank app (§8).

## 1. The idea in one paragraph

An app is one signed package with a manifest. The manifest lists everything the app can
do: show a tile, take over the screen, play sound, use the camera, record, add a control
page to the owner site. At install, the Mirror shows that list in plain words and the owner
approves each item. Anything not declared, or declared and not approved, is refused by the
platform rather than by the app. A store is a signed index on GitHub that points at
packages published as GitHub release assets. Anyone can run their own store; a Mirror only
trusts the stores its owner adds.

## 2. Principles

1. **The manifest is the consent.** Sensitive behaviour is allowed only when it is declared
   and approved. This includes behaviour the platform otherwise forbids, such as sound with
   no card or recording with no indicator (§5). Approval is per capability, shown at
   install, revocable at any time in **Apps**, and an update that adds a capability waits
   for approval while the old version keeps running.
2. **Undeclared is refused, not merely discouraged.** Each capability is enforced where the
   resource lives: the media manager, the camera broker, the display placement core, the
   egress proxy and the owner site router. An app's code is never trusted to hold back.
3. **Defaults stay strict.** System sounds, agents and any app that has not declared an
   exception keep today's rules: no sound without an on-screen message, and a camera
   indicator while anything uses the camera.
4. **Some lines no manifest can cross** (§5.3), for example camera frames to an agent key or
   MCP, or a third-party app holding both the camera and the internet.
5. **No per-unit anything.** Packages, catalogs and keys are the same for every Mirror.
   Owner keys and owner-added stores live on the data partition, never in the image.

## 3. Packages

The package format is the one in the apps skill: `<id>-<version>.lmapp` (ustar),
`app.json`, `files.json` with a sha256 and size for every file, and `files.json.sig`
(`ssh-keygen -Y sign -n lumenos-app`). Installed code lives under
`/opt/lumenos/apps/<id>/<version>` with a `current` link. Data lives under
`/var/lib/lumenos/apps/<id>/`. Install is exact and uninstall leaves no trace outside those
prefixes. This design adds:

- `media/`: bundled sounds and videos, each listed in the manifest (§4.4). The package
  never names a path at runtime; the media manager plays them by id.
- `panel.json`: a declarative control page for the owner site (§6), optional.
- Size limits rise from 8 MiB to **64 MiB per package** when `media/` is present. Video is
  H.264 in MP4 (the format the media manager plays today). Larger libraries are uploaded by
  the owner (§4.4), not shipped.

## 4. Manifest additions (`app.json` schema 1)

Everything in the apps skill stays (`id`, `name`, `version`, `publisher`, `platform_api`,
`widgets`, `service`, `settings`, `data`, `privacy`). This design adds `capabilities`,
`exceptions`, `media` and `panel`.

### 4.1 Capabilities

`capabilities` replaces the loose `permissions` object with one list of names. Each name
has a tier, a plain-language install line, and an enforcer.

| Capability | Tier | Install line the owner reads | Enforced by |
|---|---|---|---|
| `display:card` | 1 | Show messages on the Mirror | display core |
| `display:ambient` | 2 | Show a tile on the face | catalog assembly |
| `display:stage` | 2 | Take over the whole screen for up to N seconds | display core (`limits.stageMaxS`) |
| `media:play` | 2 | Play its sounds and videos | media manager |
| `media:library` | 1 | Keep a library of sounds and videos you upload (up to N MB) | owner site upload, quota |
| `presence:read` | 2 | Know when someone walks up | presence broker |
| `camera:preview` | 3 | Show you a live camera view on your owner page | camera broker (owner session only) |
| `camera:record` | 3 | Record short video clips (up to N s, kept N days) | camera broker |
| `mic:record` | 3 | Record sound with those clips | audio capture broker |
| `net:<host>` | 1 | Connect to `<host>` | egress proxy |
| `secrets:<name>` | 1 | Store a secret you enter | settings helper |
| `panel` | 2 | Add a control page to your owner site | owner site router |

Tier 1 is granted with install. Tier 2 is a separate toggle at install, off by default.
Tier 3 needs a separate approval per capability, with the password re-entered.

`limits` bounds what was granted, and the install prompt shows the numbers:

```json
"limits": {"stageMaxS": 15, "volumeMax": 0.8, "recordMaxS": 20, "keepDays": 14, "libraryMB": 200}
```

The owner can lower any limit in Apps. An app can never raise one past what was approved.

### 4.2 Exceptions

An exception switches off one default protection. It is shown separately from
capabilities, with a warning, and each one needs its own tick:

| Exception | What it allows | Requires |
|---|---|---|
| `sound-without-card` | Play sound with nothing on screen | `media:play` |
| `record-without-indicator` | Record without the camera indicator on the glass | `camera:record` |
| `stage-breaks-calm` | Sudden, loud or fast content on the stage (no fade-in, no calm limits, no strobe limit) | `display:stage` |

Exceptions apply only to actions **the owner starts** from the app's panel, or to a trigger
the owner armed there (for example "next time someone walks up"). A background service can
never use an exception on its own. The owner site still shows a "recording" badge to the
owner while a capture runs, and every exception use is audited (§7).

### 4.3 Owner-started vs automatic

Every action carries an origin: `owner` (a click in the panel, or a trigger armed from it,
which expires after `armMaxS`) or `app` (the service acting by itself). The enforcers
accept exceptions only with origin `owner`. This lets a prank app do something surprising
when the parent asks for it, while ruling out an app that plays sounds at 3 a.m. by itself.

### 4.4 Media

```json
"media": {
  "bundled": [
    {"id": "creak", "kind": "audio", "file": "media/creak.wav", "title": "Door creak"},
    {"id": "face", "kind": "video", "file": "media/face.mp4", "title": "Face in the glass", "seconds": 4}
  ],
  "library": {"kinds": ["audio", "video"], "maxItemMB": 40}
}
```

- Bundled media is hashed in `files.json` like any other file.
- Uploads go only through the owner site into `/var/lib/lumenos/apps/<id>/library/` and are
  checked (container, codec, duration, size) before they are listed. The app gets library
  item ids, never paths.
- The media manager's registry today is a single root-owned file. It gains per-app entries
  that the package manager writes from the manifest and the library index. It still plays
  nothing outside its registry.

## 5. How the existing rules change

### 5.1 Sound

The rule "never play a sound without an on-screen card" stays the default for everything.
`sound-without-card` is the only way around it: declared, approved, and used only for
owner-started actions.

### 5.2 Camera and microphone

The apps skill's camera rules stay, with these changes:

- **Rule 3 (system indicator while capturing):** the indicator stays the default.
  `record-without-indicator` removes it from the glass only. It never removes the owner-side
  badge or the audit entry.
- **Rule 6 (no HTTPS route returns frames):** narrowed. Frames and recordings go **only** to
  the logged-in owner session on the owner site, and only for an app granted
  `camera:preview` or `camera:record`. Agent keys, MCP and app services still never receive
  them. Preview is low frame rate (target 5 fps JPEG), stops when the page closes, and has
  a hard session limit.
- **Rule 5 (camera or mic plus `net:` refused for third parties):** kept. An app with camera
  or mic capabilities gets no network, so recordings cannot leave the Mirror except through
  the owner downloading them.
- Apps still never open a device. The camera broker and the capture broker do the capture
  and write files into the app's data directory.

### 5.3 Lines no manifest can cross

- Camera frames, recordings or microphone audio to an agent key, MCP or any network
  destination.
- Camera or microphone together with `net:` for a non-release publisher.
- Raising a `limits` value past what the owner approved, or acting on an exception with
  origin `app`.
- Overriding "Pause camera and microphones", which stops every capture and cancels armed
  triggers.
- Drawing over the system indicator when it is shown.
- Shipping JavaScript that runs in the face or on the owner site (§6).

## 6. Owner panel (the control page)

Boo needs a phone page with buttons, a live preview and a recordings list. Running
app JavaScript on the owner site would let any app act as the owner, so v1 panels are
**declarative**. `panel.json` lists blocks from a fixed set, and the owner site draws them
with its own React components:

| Block | Shows | Sends |
|---|---|---|
| `media-grid` | Tiles for bundled and library media, filtered by kind | `play {media_id, mode}` |
| `preview` | Live camera view (needs `camera:preview`) | nothing |
| `record-toggle` | Record button with a countdown (needs `camera:record`) | `record {seconds}` |
| `arm` | "Next time someone walks up, play …" (needs `presence:read`) | `arm {media_id, expires_s}` |
| `recordings` | Clip list: watch, download, keep, delete | `recording.*` |
| `upload` | Add a file to the library (needs `media:library`) | owner site upload |
| `settings` | The app's settings schema | settings helper |

Each send goes to the control server, which checks the grant, applies `limits`, tags the
origin as `owner`, and calls the right enforcer. An app with a service can add its own
verbs (`action` blocks, as in the apps skill settings schema), but those reach its service,
never a device.

## 7. Audit

Each exception use and each capture writes one metadata line (app, action, origin, start,
duration, media id), never content. **Apps → Boo → Activity** shows it. Audit lines cannot
be turned off per app.

## 8. The reference app: Boo

A prank app for the family: play a sound or a jump-scare video from your phone, watch the
live camera, and record the reaction.

```json
{
  "schema": 1,
  "id": "boo",
  "name": "Boo",
  "description": "Family pranks: sounds, jump scares and reaction clips, started from your phone.",
  "version": "1.0.0",
  "publisher": {"id": "lumenos-examples", "name": "LumenOS examples"},
  "platform_api": {"app_api": [1, 1]},
  "privacy": "very-high",
  "capabilities": ["display:stage", "media:play", "media:library", "presence:read",
                   "camera:preview", "camera:record", "mic:record", "panel"],
  "exceptions": ["sound-without-card", "record-without-indicator", "stage-breaks-calm"],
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

No `net:` and no `service`: Boo has no network and no background code. Everything happens
from the panel through platform enforcers. The public example ships harmless placeholder
media; a family's own scare clips go into the library and never reach GitHub.

What the owner sees at install:

> **Boo** by LumenOS examples. Privacy: very high.
>
> **Needs your OK:** take over the whole screen for up to 15 s · play its sounds and videos
> (up to 80% volume) · know when someone walks up · add a control page to your owner site.
>
> **Protected (password):** show you a live camera view · record clips up to 20 s, kept
> 14 days · record sound with them.
>
> **Turns off a protection (tick each):** play sound with nothing on screen · record without
> the camera light on the glass · allow sudden, loud content on the full screen.
>
> Boo cannot use the internet. Clips stay on this Mirror.

## 9. Stores on GitHub

### 9.1 Layout

A store is a git repository plus releases. **Decided (2026-12-28):** the LumenOS store lives
in the `apps/` folder of this repository for now. It moves to its own repository when a
second publisher appears; the index format does not change, only the URL.

```
apps/
  store.json               {"schema":1,"name":"LumenOS apps","publishers":"publishers/allowed_signers"}
  publishers/allowed_signers   publisher keys, namespace lumenos-app
  <id>/app.json            the manifest, plus the package sources
  <id>/README.md           what it does, screenshots
```

A CI job builds the packages and `index.json` from `apps/` and publishes them as release
assets: each package on its own `app-<id>-<version>` release, and `index.json` with
`index.json.sig` on the moving `app-index` release. App releases in this repository are
always published with Latest off, so the OS update channel's Latest release never moves.


```json
{"schema": 1, "revision": 42, "apps": [
  {"id": "boo", "version": "1.0.0", "publisher": "lumenos-examples",
   "package": "https://github.com/ril3y/lumenos/releases/download/app-boo-1.0.0/boo-1.0.0.lmapp",
   "sha256": "…", "size": 3145728, "capabilities": ["…"], "exceptions": ["…"]}
]}
```

### 9.2 Trust

- **The index** is signed with the store key (namespace `lumenos-store`). The Mirror admits a
  new index only with a valid signature and a higher `revision`, the same anti-rollback rule
  as update channels.
- **Each package** is signed by its publisher (namespace `lumenos-app`). The publisher must be
  in the store's `publishers/allowed_signers`, and the package bytes must match the index
  `sha256`. The store vouches for the publisher, and the publisher signs the code.
- **The capability list in the index must equal the package manifest's**, so the store page
  and the install prompt cannot disagree.
- **Adding a store** is an owner action: a URL plus the store's public key, shown as a
  fingerprint. The image may ship the LumenOS store as a default entry, removable like any
  other. Store keys and owner-added publishers live in `/var/lib/lumenos/apps/trust/`.
- **Local and developer packages:** the owner can install a package signed with a key they
  added (for example their development key) without any store. It shows as "Installed from
  file".

### 9.3 Review

For the LumenOS store, adding an app is a pull request to `apps/<id>/`. A tier 3 capability
or any exception needs a maintainer's review (Codex) before the index includes it. Other
stores set their own rules.

## 10. Developer loop

Same shape as the UI developer channel:

1. `make app-dev APP=apps/boo` builds `boo-1.0.0-dev.YYYYMMDD.N.lmapp` and signs it with the
   developer key (`lumenos-development`, namespace `lumenos-app`).
2. `scripts/dev/serve-dev-channel.py` serves a development store index for the build.
3. The owner adds the development store once (URL + key). It is labelled "Development" in
   Apps, and its apps show a dev badge.
4. Each install goes through the same prompt: capabilities are approved again on every
   development install that adds one.

## 11. What must exist first

| Piece | State today | Needed for |
|---|---|---|
| Media manager (video and audio by id) | Built; video not yet qualified on the glass; media cards refused on the current release | `media:play`, `display:stage` |
| Camera broker (camhub) | Built for presence and light; no preview or record path | `camera:preview`, `camera:record` |
| Audio capture broker | Microphone capture works; no broker for apps | `mic:record` |
| Package manager (install, verify, uninstall, receipts) | Design only | everything |
| Store fetcher and admission | Design only; reuse the update channel verifier | stores |
| Owner site Apps view (prompts, revoke, activity, panels) | Only a placeholder "Apps" panel in Updates | install, panels |

Suggested order: package manager plus file install with a local key; owner panel blocks
for `media-grid` with `media:play` and `display:stage` (Boo's first version: sounds and
jump scares, no camera); then the camera broker's preview and record paths; then stores.

## 12. Open questions

Decided 2026-12-28: the store lives in `apps/` in this repository (§9.1), and
`stage-breaks-calm` has no strobe or flash limit: the content is the owner's choice, made at
install with the exception's own tick. Still open:

1. Should a recording's retention default to 14 days, or to keeping nothing unless the owner
   presses Keep?
2. Do armed triggers survive a reboot? (Proposed: no.)
