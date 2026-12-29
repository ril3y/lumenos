---
name: lumenos-apps
description: Plan, design or build an app for a LumenOS Mirror (a widget on the face, a background data fetcher, or both), or explain how apps, permissions and the face fit together. Use when asked to "make an app/widget for the Mirror", add a data source to the face, or decide where a Mirror feature belongs. For showing a one-off answer on the Mirror, use the lumenos-mirror skill instead.
license: MIT
metadata:
  version: 0.1.0
  author: LumenOS
  platforms: [linux]
  hermes:
    tags: [mirror, lumenos, apps, widgets, permissions, design]
    related_skills: [lumenos-mirror]
---

# Apps on a LumenOS Mirror

A LumenOS Mirror is a portrait screen behind two-way glass, read from 1–3 m while
someone stands, brushes teeth or walks past. An "app" is anything that puts its
own information on that face: a clock, weather, tides, a family locator, a stock
line, an agenda.

**Read this first: most of the app package platform is a design, not shipped
code.** Before you build, check the status table and use only the paths marked
*works today*. Never tell the user an app is installed or running unless the
Mirror's settings page or API shows it.

## What works today and what is planned

| Piece | Status | Where it lives |
|---|---|---|
| Agent cards: text, markdown, status and notify messages on the face | **Works today** | Display API v1 (`/v1/show`, `/v1/notify`, `/v1/clear`, `/v1/state`; MCP `show`/`notify`/`clear`/`get_state`). See the lumenos-mirror skill |
| Image, gallery, video and audio cards | Built and in review; **refused on the current release** (`capability_unavailable`) | Media v1 branches |
| Clock, alarms and timers by voice or agent | Built and in review; not on the current release | Clock v1 branches |
| Built-in face widgets: `clock`, `date`, `greeting`, `brief`, `weather-now`, `forecast`, `tides`, `wordmark`, `agent-main` (cards), `toasts`, `keep-clear` | **Works today** | `services/lumenos-control/server/face.py` `CATALOG` |
| Face editor: boxes, pages, schedules, a motion page, text scale | **Works today** (owner only) | Owner settings site, Face view |
| Services view: start/stop, Automatic/Manual/Off for image services | **Works today** (owner only) | `services/lumenos-control/server/services/*.json` |
| Signed app packages (`.lmapp`), the `pkg:<app>/<widget>` catalog, per-app fetcher sandbox, egress proxy, Apps view with permission prompts | **Planned (design only)** | This file, §"The app package" |
| Native app socket (`app.sock`), sensor brokers, camera/mic sessions | **Planned (design only)** | This file, §"Permissions" |

So today there are two honest ways to put something new on the face:

1. **Push it as an agent card.** Something off the Mirror (an agent, a cron job on
   zeus) fetches the data and posts a card with a short `ttl_s` and `replace:true`,
   on a schedule. It needs no Mirror changes, only an owner-created key with
   `cards:write`. This is the right answer for "show my top headlines", "stocks
   at 9:30", "Hermes' summary of my email".
2. **Add a first-party widget to the image.** The renderer is in the lumenos-ui
   repo, the catalog entry goes in `face.py` `CATALOG`, and its data fetcher is an
   image service. This is a reviewed code change (Codex signs off) and ships through
   an OS or UI update. Use it only for things every Mirror should have.

Anything that needs a self-contained installable package waits for the package
platform below. Design it to that contract now so it drops in later.

## Rules every app follows (face design)

- **Type ladder (px at scale 1):** display 150, hero 120, title 64, glance 48,
  read 36, meta 28. The 28 px floor scales with the owner's text scale
  (0.85, 1, 1.25, 1.5). Text never shrinks to fit. When space runs out, show
  fewer rows, then use an ellipsis, then drop the widget (`dropAtScale`).
- **Calm and black.** Use accents on black, never colour as the only signal, no
  thin weights under 64 px, no flashing, tickers or zooms. Fades are 300–500 ms.
- **Unavailable is a state, never a blank.** Show "Weather unavailable" at glance
  size. Stale data shows its age ("as of 8:12") and is never presented as live.
  Never invent sample values on the glass.
- **Apps render, the platform fetches.** Widgets get a validated data snapshot and
  draw literal text. Polling, network access, secrets and privileged settings
  belong to services, not to the face's JavaScript.
- **No secrets in the face document.** Tokens, account ids and coordinates never
  go into the face layout: it is history-tracked and visible on the owner site.
- **Mirror-first sizes.** The face is 1080×1920 portrait with a keep-clear band
  where a face is reflected. Agent cards appear in the main field. Ambient tiles
  sit in the top and bottom bands.
- **Sound needs a visible message.** Never play a sound without an on-screen card
  that says what it is and what to do. The only exception is an installed app whose
  manifest declares `sound-without-card` and whose owner approved it, for actions the
  owner starts ([docs/app-store.md](../../../docs/app-store.md) §4.2).

## Permissions (the model all apps use)

Remote agents, native apps, the voice service and first-party widgets all call one
contract core (validation, grants, limits, placement, TTL, rate limits, audit).
Only the identity proof differs: an owner-created bearer key for agents over LAN
HTTPS, the app's own system identity over a local socket for native apps (planned).
An app never gets more than an agent with the same grants.

| Tier | How it is granted | Permissions |
|---|---|---|
| 1, normal | Listed at install, granted with it | `display:card`, `display:notify`, `state:read`, `storage` (own directory), `location:coarse` (owner-set place, never GPS), `net:<host>` (egress only to declared hostnames), `secrets` (named secret settings) |
| 2, sensitive | Separate toggle at install, off by default | `display:ambient` (a tile on the idle face), `display:stage` (full screen), `media:play`, `presence:read`, `gesture:read`, `voice:intents` |
| 3, protected | Owner approval per app, revocable | `camera:frames`, `mic:audio` |

Camera and microphone rules:

1. No app opens a device. Image-owned brokers own `/dev/video*` and the capture
   devices. Apps run with `PrivateDevices=yes` and without the `video`/`audio` groups.
2. Ask for derived signals first ("someone is there", "a swipe", "wake word"). Raw
   frames or audio are only for apps that truly need pixels or sound.
3. While any app receives frames or audio, the face shows a fixed system indicator
   with the app's name. Apps cannot draw over it.
4. Access is by bounded session (renewable), only while granted, awake and not
   paused, and it ends on revoke, sleep or quiet hours.
5. Raw camera/mic plus any `net:` grant is shown as a distinct warning. For
   third-party apps that combination is refused.
6. No HTTPS or MCP route ever returns frames or audio, to anyone.
7. "Pause camera and microphones" stops capture for everyone. Presence then reports
   "unknown", never a fake "absent".
8. Audit logs record metadata only (app, start, stop, duration), never content.

Apps are written by the owner and the owner's agents today. The model allows
third-party publishers later (publisher keys, a signed catalog, review for tier 3).

## The app package (planned contract)

One app is one self-contained signed package. Nothing about the app lives anywhere
else in the image or in the face document.

```
family-1.0.0.lmapp            ustar tar, regular files and directories only
  app.json                    manifest
  files.json                  {"schema":1,"files":{"<path>":{"sha256":"…","size":N}}}
  files.json.sig              ssh-keygen -Y sign -n lumenos-app
  service/main.py             optional fetcher (Python 3 stdlib + the lumenos_app SDK)
  schemas/<snapshot>.schema.json   data contract
  sample/<snapshot>.json      editor sample; must validate; never shown on the glass
  assets/icon.svg             ≤ 16 KiB sanitised SVG
  LICENSE
```

Install refuses links, device files, `..`, absolute paths, paths not listed in
`files.json`, names outside `^[a-z0-9][a-z0-9._/-]{0,127}$`, more than 256 files or
more than 8 MiB.

### `app.json` (schema 1)

```json
{
  "schema": 1,
  "id": "family",
  "name": "Family",
  "description": "Where the family is, as place names.",
  "version": "1.0.0",
  "publisher": {"id": "owner", "name": "Owner"},
  "platform_api": {"app_api": [1, 1]},
  "permissions": {
    "net": ["api.example.com"],
    "location": "none",
    "secrets": ["token"],
    "display": ["ambient"],
    "presence": false, "camera": false, "microphone": false
  },
  "widgets": [
    {"id": "members", "name": "Family", "template": "rows", "snapshot": "members",
     "minW": 440, "minH": {"0.85": 88, "1": 104, "1.25": 128, "1.5": 152},
     "dropAtScale": null, "opts": {}, "sample": "sample/members.json"}
  ],
  "service": {"entry": "service/main.py", "runtime": "python3",
              "modes": ["automatic", "manual", "off"], "default": "automatic",
              "memoryMax": "48M", "cpuQuota": "10%", "sleepPolicy": "pause"},
  "settings": {"fields": [
    {"id": "token", "type": "secret", "label": "Access token",
     "help": "How to get it, in one or two plain sentences."}
  ]},
  "data": {"snapshots": {"members": {"schema": "schemas/members.schema.json",
            "maxBytes": 16384, "staleAfterS": 600, "unavailableAfterS": 3600}}},
  "assets": {"icon": "assets/icon.svg"},
  "privacy": "high"
}
```

- `id` matches `^[a-z][a-z0-9-]{0,31}$` and is immutable. Versions are semver, and
  downgrades are refused.
- Anything not listed in `permissions` is denied. `net` takes exact hostnames only,
  port 443, at most 8, no wildcards.
- An update that adds permissions waits for owner approval, and the old version
  keeps running until then.

### Widgets render from templates, not app code

Each widget becomes the catalog entry `pkg:<app>/<widget>` and uses a
platform-owned template, so no package JavaScript runs in the face:

- `stat`: label, value (hero or glance size), sub-line.
- `rows`: up to 8 rows of `{key, label, value, sub?, time?, trend?, tags?, emphasis?}`,
  with the header, retreat ladder and stale/unavailable states built in. It also
  accepts the opts `maxRows`, `header`, `showSub`, `rowKeys` and `hideTags`.
- `alert`: severity, headline and sub-line. It collapses when empty.
- `text`: up to 3 lines at read size, plus attribution.
- `view:<module>`: only for packages signed with the LumenOS release key (the clock,
  the tide curve).

Opts are a closed schema: booleans, bounded integers, strings with `enum` or a
`pattern` (max length 40), and arrays of those (max 8 items). There are at most 12
opts, with no objects and no free text. Owners set opts in the face editor.

### Data contract: fetcher → widget

The fetcher atomically writes `/run/lumenos/apps/<id>/<snapshot>.json`:

```json
{"schema": 1, "ts": 1798000000, "status": "live",
 "data": {"rows": [{"key": "a", "label": "Alex", "value": "Home",
                    "time": {"epoch": 1797999000, "style": "since"}}]}}
```

- `status` is one of `live`, `stale`, `unavailable`, `auth_expired`,
  `rate_limited`, `not_configured`. Add a `message` of at most 64 characters when it
  helps the owner act ("Token expired: replace it in Apps → Family").
- `data` must match the package schema and the template shape, with
  `additionalProperties:false` throughout and no more than `maxBytes`.
- Include only what the widget shows: no coordinates, addresses, tokens, emails or
  phone numbers. The platform checks this at runtime.
- The web server serves only `/api/apps/<id>/<snapshot>` for installed apps,
  validates it again, and turns bad data into "unavailable".

### The fetcher sandbox

The package never supplies unit text. The package manager generates a fixed unit
with `DynamicUser=yes`, `ProtectSystem=strict`, `PrivateDevices=yes`, no
capabilities, `RestrictAddressFamilies=AF_UNIX`, `IPAddressDeny=any`, and memory and
CPU limits.

- **Network:** the only way out is the app's own socket on the image's egress
  proxy, which allows `CONNECT host:443` only to the granted hosts and refuses
  private addresses. Use `lumenos_app.http`. TLS stays end to end.
- **Secrets:** use `LoadCredential` only (`$CREDENTIALS_DIRECTORY/<name>`), written
  by the owner site. Never log, snapshot or display them.
- **Config:** the owner's non-secret settings are a read-only
  `/etc/lumenos-app/config.json`. A settings change restarts the unit.
- **Sleep:** with `sleepPolicy: "pause"` the unit stops while the face sleeps or no
  page uses its widgets. That saves API quota and is better for privacy.
- **Services view:** the app's fetcher appears there with Start/Stop/Restart and
  Automatic/Manual/Off, like the image services.

### Owner settings

The Apps view renders the `settings` fields: `text`, `secret` (masked, write-only),
`bool`, `int`, `enum`, `list` and `action`. An `action` is a button that runs a fixed
fetcher verb such as `validate` or `discover` for at most 10 s and returns a small
JSON result (for example a picker of family members). Put the "how to get this
token" instructions in the field's help text, in plain words.

### Install, update, uninstall

1. Verify `files.json.sig` (namespace `lumenos-app`) against the LumenOS release key
   or the owner's trusted keys: the owner key made on the settings page, plus an
   agent-publisher key on zeus that the owner adds. Unsigned packages need an
   explicit owner override with the Mirror password.
2. Check `platform_api`, the id and the version order, then every file's hash and size.
3. Stage, fsync, then rename to `/opt/lumenos/apps/<id>/<version>` and swap `current`.
   Data lives in `/var/lib/lumenos/apps/<id>/`, outside the OS A/B slots.
4. Show the permission prompt (tier 1 / tier 2 / tier 3 groups), record the grants,
   create the unit and Services entry, and rebuild the live catalog.
5. **Updates** run the same checks. The new version must write a valid snapshot
   within 120 s, or the platform rolls back to the previous version and marks the
   bad one.
6. **Uninstall or revoke** applies at once. Widgets in stored faces keep their box
   and show "App not installed" in the editor (a warning, not an error).

## How to build an app (checklist)

1. **Decide the path:** agent card (works today), first-party widget (image change,
   reviewed), or package (planned). Say which, and why, to the user.
2. **Write down what the glass shows:** the template, rows, the empty, stale and
   unavailable states, and the size at each text scale. Check the size against the
   type ladder before writing code.
3. **List the permissions** and justify each one. Prefer derived signals to raw
   sensors. Never ask for camera or microphone with network access.
4. **Define the snapshot schema first,** then the fetcher, then the sample data.
5. **Test without hardware:** validate the sample against the schema, run the
   fetcher against recorded responses, and render with the UI test fixtures.
6. **Use primary sources for every external API** (docs URL, rate limits, terms).
   Mark unofficial APIs as such and tell the user the risk.
7. **Get review:** Codex signs off on code, and the owner approves installs and
   permissions. Agents never install apps, grant permissions or change settings on
   their own.

## What agents must not do

- Do not claim an app is installed, granted or running without evidence from the
  settings page or API.
- Do not use SSH, shell access or file copies to put app code on a Mirror. Installs
  go through the owner's settings site.
- Do not put secrets in cards, face documents, snapshots, logs, mail or commits.
- Do not draw imitation system UI (the listening card, the camera/mic indicator,
  approval prompts).
- Do not hard-code one unit's IP, keys or hashes. Apps must work on any LumenOS
  Mirror.
