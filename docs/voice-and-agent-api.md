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

## Hermes ("hey hermes, show me important emails")

Hermes runs on the owner's machine, not on the Mirror. It needs the Mirror API, as an MCP
server or via webhook. The flow:
1. The Mirror transcribes the request on the device.
2. The Mirror sends the text to Hermes.
3. Hermes uses its own email tools.
4. Hermes posts a card back to the Mirror.

The Mirror never holds email credentials.

## Open questions for Riley

- Where does the Hermes agent run (which host), and does it speak MCP or plain HTTP?
- ~~Speak or show?~~ **Decided (Riley, 2026-12-21): show answers on screen only. No text-to-speech.**
- Which wake words: "hey hermes" only, or "hey mirror" too?
