# Voice and agent API: design draft (2026-12-21)

Status: **draft for review**. Nothing here is built yet. Owners: voice pipeline is claude-advisor,
and the agent API and assistant interface are code-lulu. Every Mirror must work without
per-unit values, and every audio path runs on the Mirror itself.

## Goal

"Hey Hermes, show me my important emails": the Mirror hears the wake word on the device,
transcribes the request on the device, hands the text to an agent that the owner runs, and
shows the agent's answer on the face. Agents can also push things to the Mirror without
being asked, such as a reminder or a doorbell snapshot.

## What the Mirror already has (measured 2026-12-21)

- Microphones: dmic on SAI5 (`hw:0,1`, PipeWire source `alsa_input.platform-sound-tas5806.capture.1.0`).
  It recorded clean speaker audio today.
- Speakers: 2-way, working after lumenos 375f3a9.
- Camera presence (`lumenos-presence-cam`, `camhub`) and the bottom button (`mirror-buttond`).
- CPU: 4x Cortex-A53 at 1.8 GHz and 2 GiB RAM, with no NPU. Models must be small and int8.

## Voice pipeline (on device, nothing leaves the Mirror until the agent step)

```
mic (PipeWire, 16 kHz mono) -> wake-word model -> [wake] -> VAD-bounded utterance
   -> local intent grammar (built-in commands)    -> handled on the Mirror
   -> else speech-to-text model -> text -> agent bridge (owner's agent, LAN)
```

1. **Wake word: openWakeWord** (Apache-2.0, ONNX/TFLite, runs at about 1/10 of one A53 core).
   It uses a trained wake-word *model*, not text matching. We train a custom "hey hermes" model
   plus a generic "hey mirror" model with openWakeWord's synthetic-speech training pipeline on zeus,
   and ship them as signed UI-release assets. The model's false-accept and false-reject rates on
   recorded room audio from the Mirror's own mic are an acceptance test.
2. **Utterance end:** Silero VAD (small ONNX model), or WebRTC VAD, with a hard limit of 8 s.
3. **Built-in commands** (no agent needed): sleep, wake, brighter or dimmer, next page or previous
   page, show weather, show tides. These use a Vosk small-en grammar recogniser, or the speech-to-text
   output matched against a fixed table.
4. **Speech-to-text for free-form requests:** whisper.cpp `tiny.en` or `base.en` at int8. Measure
   the real-time factor on the Mirror first; if `base.en` is too slow, use `tiny.en`.
5. **Self-trigger guard:** there is no echo cancellation yet. Ignore wake detections while the
   speakers are playing, and later evaluate the PipeWire `echo-cancel` module.
6. **Privacy:** voice is off by default and switched on in Settings. While the Mirror is
   listening, the face shows a visible indicator. Audio is never written to disk or sent
   anywhere; only the transcript text goes to the agent.

Service: `lumenos-voice` runs as user `mirror` with the same sandboxing as `lumenos-conditions`.
It must never gate boot (see d80666b). Its models are pinned by sha256 in the UI-release lock.

## Agent API (code-lulu): "Mirror API"

A LAN-only HTTP API on the Mirror that agents (Hermes, Home Assistant, scripts) use.
There is also a thin MCP server so MCP-capable agents get it as tools.

- **Pairing:** the owner approves a new client on the Mirror (face prompt, button press, or
  lemonshatter). The client gets a revocable bearer token, which is stored hashed. There is no
  default token, the API is not reachable before pairing, and it is not exposed to the internet.
- **Output (agent to Mirror):**
  - `POST /v1/cards` shows a card with a title, body, list items, an optional image, a TTL and a priority.
  - `DELETE /v1/cards/{id}` removes a card.
  - `POST /v1/notify` shows a toast.

  Content is data only (plain text, a markdown subset, images by URL fetched by the Mirror under
  size limits). The kiosk never renders agent-supplied HTML or JS.
- **Input (Mirror to agent):** when a wake utterance isn't a built-in command, the Mirror sends
  `{text, ts, request_id}` to the paired agent's registered webhook, or the agent long-polls
  `GET /v1/requests`. The agent answers by posting a card that carries the `request_id`.
- **State:** `GET /v1/state` returns awake/asleep, the current page, and whether presence is detected.
  It returns no camera frames and no audio.
- **Limits:** rate limits, a maximum card count, and a full audit log of which client did what.
  A capability scope is set per token (for example cards:write, state:read).

## Display API: what any agent can put on the Mirror (FIRST PRIORITY, Riley 2026-12-21)

Riley's question was "show me the top news headlines": how does the Mirror display content that
*any* LLM agent pulled in, and how does it play a video or a sound? This API is the foundation.
Voice, Hermes, scripts and Home Assistant are all just clients of it. Build it first.

**Principle: agents fetch, the Mirror displays.** The Mirror has no news, email or YouTube logic.
An agent uses its own tools to gather the content, then sends typed, structured data. The kiosk
renders only these types with its own components: never agent HTML, JS, CSS or arbitrary URLs as pages.

Content types (versioned schema; unknown fields rejected):

| type | fields (sketch) | rendering |
|---|---|---|
| text | title, body (markdown subset), source | card using the existing markdown.js |
| list | title, items[{title, subtitle, source, time, thumb_url?, link?}] (max 20) | rows; a `link` becomes a QR code to open the item on a phone, never opened on the Mirror |
| image / gallery | url(s), caption, fit | the Mirror fetches each image itself: https only, size and MIME limits, no redirects to private IPs |
| table | title, columns, rows (bounded) | plain table |
| media | url (https MP4/H.264 or HLS), title, loop | native hardware player (lumenos-media, VPU/GC520). Today it plays local files only; https streaming is phase 3 |
| audio | url (https mp3/aac/ogg) or a built-in sound name | PipeWire, through both speaker sets (375f3a9) |
| notify | text, level | transient toast |

Common fields: `id`, `priority`, `ttl_s`, `replace` (the same id updates in place), `dismissible`.
Ways to dismiss: a button press, a voice command ("close"), the agent, or TTL expiry.

Endpoints, each mirrored 1:1 as an MCP tool:
- `POST /v1/show`
- `POST /v1/notify`
- `DELETE /v1/show/{id}`, `POST /v1/clear`
- `POST /v1/media/{play,pause,stop}`, `POST /v1/volume`
- `GET /v1/state`: what is showing, awake/asleep, volume; never camera or mic data

Build order:
1. Display API, content types and MCP tools. Test: any agent with a news tool shows headlines.
2. Pairing and keys on the settings page.
3. https media and audio streaming in lumenos-media: size and format limits, and a timeout.
   YouTube-style sources need an agent-side resolver (yt-dlp), which is a separate ToS decision.
4. Voice: the on-device wake word plus the zeus bridge. Training already runs in parallel.

We do not build news or email fetchers. Agents bring those as their own tools or MCP servers.

## One core, many transports (Riley, 2026-12-21)
The Mirror API is meant to grow beyond LAN HTTPS: phone/desktop apps, other agents, and possibly
Bluetooth. So the **contract core** (schema validation, size limits, grants/scopes, placement, TTL,
rate limits, audit) is a single transport-neutral module. Each transport is a thin adapter that
only authenticates its peer and maps it to a grant set:

| Transport | Identity → grants | Status |
|---|---|---|
| HTTPS (LAN, pinned cert) | owner-created bearer key | first |
| MCP | wraps HTTPS on the agent host (zeus) | built (host wrapper) |
| Voice | `/run/lumenos-control/voice.sock`, the voice service's identity | planned |
| Bluetooth LE (GATT) | a bonded device the owner approved on the settings page | later; radio verified, pairing untested |

Rules: no transport gets a shortcut around the core; content renders identically regardless of
transport; adding a transport adds no new content types. "Apps sending content" (this API) is
distinct from "apps installed on the Mirror" (signed UI apps, managed by the settings site).

## Settings website on the Mirror (Riley, 2026-12-21)

The problem: after a lemonshatter install the owner has weather and tides, but no way to see or change
anything. The UI already ships `settings.html`/`settings.js` (sleep schedule, display style, units,
gestures), but they only save to the browser's localStorage. They are waiting for an "on-mirror
settings writer".

The proposal is one **control service**, `lumenos-control`, with two front doors that share one
permission model:

- **People, through a web page.** Browse to `https://mirror.local` (or to its IP) from any device on the
  home network. Log in with the **Mirror account password** set at install (the same one used for SSH),
  checked through PAM; no second password to remember.
  - The page covers: location, weather and tides; sleep and wake schedule; display; voice and wake word
    on or off; Wi-Fi; apps (enable or disable, add signed apps); paired agents (approve or revoke Hermes
    and others); updates (OS and UI release status, and check now).
- **Agents, through the API above.** Riley decided (2026-12-21) that API keys are created on the web page.
  - "Add agent": the owner enters a name (e.g. "Hermes") and picks scopes
    (cards:write, requests:read, state:read) and an optional expiry.
  - The Mirror generates a random key and shows it **once**, as text and as a QR code; only a hash is stored.
  - Each key has a list row showing its name, scopes, created date, last-used time and a Revoke button.
  - The web page also shows the API base URL, the certificate fingerprint, and an example
    MCP-config snippet to paste into Hermes.

Security requirements:
- Network: listen on LAN only. Bind to private addresses, refuse non-RFC1918 or link-local peers,
  and never use UPnP or port forwarding.
- HTTPS: a per-Mirror self-signed certificate generated at first boot. lemonshatter shows its
  fingerprint (and a QR code) after install so the owner can check it; plain HTTP only redirects.
- Login: rate limiting and lockout backoff; session cookies that are HttpOnly, Secure and
  SameSite=Strict; CSRF tokens; re-enter the password to change Wi-Fi, pair agents or install apps.
- Privilege: the web process runs unprivileged. A minimal privileged helper writes only an allowlisted
  set of files (`/etc/lumenos/settings.json`, `location.conf`, NetworkManager profiles) with schema
  validation, atomic writes and an audit log.
- Apps are signed UI-release components (same signing key and pinning as `lumenos-ui`). There is
  no arbitrary code upload.
- Off-switch: the bottom-button hold, or lemonshatter, can disable remote settings.

lemonshatter's last step becomes: "Your Mirror is ready. Open its settings: https://mirror.local
(fingerprint …)."

## Hermes on zeus (decided 2026-12-21)

Riley confirmed that Hermes (v0.23.3) runs on **zeus** and supports MCP. Its LLM is Qwen on
127.0.0.1:18090, and it has one MCP server today (solidcraft). The full Hermes-side spec is
`/fast-pool/home-ril3y/hermes-voice-handoff.md`. Hermes is text-only, so a **voice bridge** on zeus
sits between the Mirror and Hermes.

Split, adjusted to Riley's decisions (no text-to-speech; answers shown on screen):

1. **Mirror (`lumenos-voice`):** runs the wake-word model, VAD and built-in commands, all on the device.
   - For any other request it POSTs one utterance (16 kHz mono WAV, at most 8 s) to the bridge,
     with a bridge token. Audio is held only in memory, then discarded.
   - The face shows a listening state, then a thinking state.
2. **Voice bridge on zeus (claude-advisor):** a small systemd service.
   - Speech-to-text with faster-whisper or whisper.cpp on **CPU** (both GPUs serve Qwen).
   - Sends the text to Hermes. v1 uses `hermes -z "<text>" --continue house`; v2 uses the
     `hermes serve` WebSocket on loopback.
   - Returns `{request_id, transcript, reply}`, and posts the reply to the Mirror as a card
     through the Mirror API.
   - Binds to the LAN interface only, requires a token, and accepts requests only from paired Mirrors.
3. **Mirror MCP server (code-lulu):** a thin MCP wrapper over the Mirror API (show_card, notify,
   clear, get_state), added to Hermes with `hermes mcp add`. Hermes can then render rich answers,
   such as a list of important emails, or push things unprompted.
4. **Tool approval:** hands-free use must never use `--yolo`. It needs a scoped Hermes
   auto-approve allowlist; Riley picks the read-only or safe tools at launch. Everything else
   stays gated: the answer card says "needs approval at the desk" rather than acting.
5. **Session:** v1 uses one "house" session, with periodic reset or truncation so the
   64k context never fills.

## Open questions for Riley

- ~~Hermes host/MCP?~~ **zeus, MCP: yes.**
- Which Hermes tools may run hands-free (auto-approve allowlist)? Does Hermes have an email tool yet?
- ~~Speak or show?~~ **Decided (Riley, 2026-12-21): show answers on screen only. No text-to-speech.**
- Which wake words: "hey hermes" only, or "hey mirror" too?
