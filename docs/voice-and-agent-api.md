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
- Should the Mirror speak answers (text-to-speech, for example Piper), or only show them?
- Which wake words: "hey hermes" only, or "hey mirror" too?
