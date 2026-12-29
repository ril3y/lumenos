# LumenOS voice bridge

Turns a "hey lumen" utterance into an answer on the Mirror, fully local:

```
Mirror (wake word, voice modal, captures request) --POST WAV, X-Lumen-Wait: 1--> voice-bridge.py
   faster-whisper STT (CPU int8 by default) --> hermes --profile voice -z ... --continue house
   --> card "Hermes: <answer>" in the Mirror's agents area (Display API text card)
   --> 200 {"status","request_id","transcript","reason"} back to the Mirror (its modal closes)
```

Spec: `hermes-voice-handoff.md` (Option B, one `hermes -z` turn per request).

## Device contract

`tools/voice-bridge-stub.py` plus the wait mode of `voice-first-class-contract.md` section 4:

| | |
|---|---|
| Request | `POST /utterance`, `Content-Type: audio/wav`, 16 kHz mono s16le, <= 20.5 s, <= 1 MiB |
| Headers | `X-Lumen-Request-Id` (16 lowercase hex), `X-Lumen-Wake-Score`, `X-Lumen-Source`, `Authorization: Bearer <token>` (when `--token-file`), `X-Lumen-Wait: 1` (or `?wait=1`) |
| 200 (wait) | when done, within 90 s: `{"status":"answered"\|"not_understood"\|"busy"\|"error","request_id","transcript"(<=300),"reason"(<=120)}`. At the one 88 s deadline: `error` "request deadline exceeded"; the bridge's own `hermes` process group is stopped and no new card is sent after expiry. Gateway work already accepted for that turn is not interrupted and its tool effects can still complete (see below). A card request already in flight may still complete: the Display API client bounds each connect, send and read to the remaining budget, not the whole exchange |
| 202 (no wait) | `{"status":"accepted","request_id":...}`; the answer arrives on the glass |
| 429 (no wait) | `{"error":"busy"}`: one request at a time; nothing is shown (wait mode: 200 `busy`) |
| 400/401/404/413/415/422 | as the stub (bad id, token, path, length, type, format) |
| 408/409 | upload deadline exceeded (the body is read in chunks against the remaining budget, so a slow sender cannot outlast it) / request id reused with different audio |
| `GET /health` | `{"status":"ok","busy":bool,"stt":...}` |

## Run

```
python3 -m venv /fast-pool/projects/lumenos-voice-bridge/venv
/fast-pool/projects/lumenos-voice-bridge/venv/bin/pip install -r tools/voice-bridge/requirements.txt
/fast-pool/projects/lumenos-voice-bridge/venv/bin/python -I tools/voice-bridge/voice-bridge.py           # 127.0.0.1:8790
/fast-pool/projects/lumenos-voice-bridge/venv/bin/python -I tools/voice-bridge/voice-bridge.py --debug   # prints transcripts (supervised tests only)
```

Options: `--bind/--port/--path`, `--token-file`, `--mirror-config` (Display API client config; the
token file is read in place, never copied or logged), `--stt-model small.en`, `--stt-device cpu`
(default, int8), `--stt-device cuda --gpu 1` (explicit A/B only: the canonical Qwen recipe uses
GPU1 for its draft), `--session house`, `--hermes-profile voice`, `--toolsets mirror`,
`--request-timeout 88`, `--answer-by bridge|hermes`, `--dry-run-cards`.
`--hermes-timeout` remains a deadline alias and rejects the old 120-second value.

The `small.en` model downloads on first start (Hugging Face cache) and then loads in about 1.5 s.
If CUDA is unavailable it falls back to CPU int8.

## Required bounded Hermes profile

The bridge fails closed unless `~/.hermes/profiles/voice/config.yaml` selects a matching custom
provider whose `extra_body` sends `max_tokens <= 384`, `thinking_budget_tokens: 0` and
`chat_template_kwargs: {enable_thinking: false}`. It requires model streaming, reasoning `none`,
at most four agent turns, a positive run budget within the request deadline, and only the
`mirror` MCP server/toolset. `--hermes-home` selects another root explicitly. No sticky active
profile is changed. The voice environment needs PyYAML, now in `requirements.txt`.

On zeus the prepared voice profile has a 384-token output cap, four tool turns and an 80-second
agent run budget inside the 88-second overall deadline. The separate coding profile uses 2048
thinking tokens, 8192 output tokens and an absolute 32768-token compaction trigger. For the
offline serialization test and prepared service units, see
`/fast-pool/home-ril3y/llm-bench/systemd/README.md`. The test captures the installed Hermes
transport/OpenAI SDK request with a mock HTTP transport; runtime server enforcement still needs
the deployment owner's check. Do not set a global server reasoning budget that overrides these
per-request fields.

Request IDs are cached in memory for ten minutes (at most 128 outcomes). A completed retry
returns its saved wait-mode result; an in-flight retry joins the original turn. It does not
re-transcribe, rerun Hermes or show another card. Different audio with the same ID is refused.
The cache is not durable across bridge restarts. Remote tool effects already dispatched cannot
be undone by cancellation. Because current Hermes runs accepted work at a gateway, the bridge
also sends `session.interrupt` for the named voice session and execution generation through
`hermes-gateway-control.py`. This helper discovers an existing owner only, never starts one,
and reports whether interruption was acknowledged. Its interpreter is resolved through Hermes'
published `--print-runtime-command` interface (`--hermes-python` can override it). Hermes core
source is untouched. The bridge prevents subsequent answer-card dispatch; the selected engine
must still be checked for cancellation propagation. An in-process STT call cannot be
preempted, but after expiry it cannot start Hermes or display a card.

## Behaviour

- Transcribe (English, Silero VAD, beam 5, 0.3 s of padding so short requests keep their first word).
  Empty, no-speech, low-confidence or typical Whisper hallucinations ("thank you", "you") show
  **Didn't catch that** and Hermes is not called.
- **Wait mode** (the Mirror daemon): the Mirror's voice modal shows listening, "You said", the
  thinking dots and errors, so the bridge shows **only the answer card**: title **Hermes**, source
  Hermes, body = the reply, `placement: card` (the agents area in the middle field; clock, weather
  and tides stay visible), `size: glance` (readable at about 3 m) or `read` for replies over 240
  characters, replaces the previous voice answer (`id: voice-request`). Errors are returned, not
  drawn.
- **Legacy 202 mode** (no wait header): show **Asking Hermes...** with "You said: ..." immediately, then run one Hermes turn
  with a prompt that says the request came by voice from the Mirror, the user is standing at it,
  the local time, and to answer in 1-3 short sentences.
- `--answer-by bridge` (default): Hermes is told not to call `show`; the bridge shows its reply in
  a card titled **Hermes** with "You said: ...". `--answer-by hermes`: Hermes calls the `mirror`
  `show` tool itself; if the usage report shows only one model call (no tool call) the bridge shows
  the text. Bridge mode was chosen as default: about 5-11 s per answer and always visible, against
  about 36 s (3 model calls) and no way to confirm the card from `/v1/state`.
- Failure or timeout shows **Hermes didn't answer** with a short reason.

## Run persistently (systemd --user on zeus)

`lumenos-voice-bridge.service` is an example user unit; nothing installs it. It binds to the LAN
address you put in its environment file (find it with `ip -4 addr`; the code has no address
built in) and refuses to start without a token file.

```
umask 077; mkdir -p ~/.config/lumenos-voice-bridge
python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > ~/.config/lumenos-voice-bridge/token
cat > ~/.config/lumenos-voice-bridge/env <<EOF
VOICE_BRIDGE_REPO=/fast-pool/projects/lumenos-core-wakeword-claude
VOICE_BRIDGE_PYTHON=/fast-pool/projects/lumenos-voice-bridge/venv/bin/python
VOICE_BRIDGE_BIND=$(ip -4 -o addr show scope global | awk 'NR==1{sub("/.*","",$4); print $4}')
VOICE_BRIDGE_PORT=8790
VOICE_BRIDGE_TOKEN_FILE=$HOME/.config/lumenos-voice-bridge/token
VOICE_BRIDGE_HERMES=$(command -v hermes)
VOICE_BRIDGE_ARGS=--hermes-profile voice --stt-device cpu --request-timeout 88
EOF
install -Dm644 tools/voice-bridge/lumenos-voice-bridge.service ~/.config/systemd/user/lumenos-voice-bridge.service
systemctl --user daemon-reload && systemctl --user enable --now lumenos-voice-bridge
loginctl enable-linger "$USER"          # keep running with nobody logged in
journalctl --user -u lumenos-voice-bridge -f
```

Check `VOICE_BRIDGE_BIND` is the address the Mirror reaches (zeus has bridge addresses too; the
first global one is usually the LAN). On the Mirror: `bridge.url` =
`http://<that address>:8790/utterance`, `bridge.allow_plaintext: true` (LAN IP literals only),
the token as the `lumenos-wakeword.bridge-token` credential, and regenerate the network drop-in
(`lumenos-wakeword --print-network-dropin`).

## Hermes safety

`hermes -z` auto-bypasses tool approvals. The bridge therefore never passes `--yolo` and limits
every turn to `--toolsets` (default only the `mirror` MCP server). Hermes freezes a session's
toolsets at creation and refuses a resume with a different `-t`, so passing `-t mirror` on every
turn fails closed if the `house` session was ever created with more tools. For a missing session,
the helper verifies the gateway's creation contract and creates `house` with a frozen `mirror`
toolset, reasoning off and a four-turn limit before the first model turn. If the gateway cannot
freeze that policy, the request fails closed. This also makes a first-turn timeout addressable.
Hermes runs in `~/.lumenos-voice-bridge` (fixed session workspace, no stray `AGENTS.md`).

To give voice more tools later (for example a Hubitat MCP), start a new session with the new
toolset list on purpose (`--session` / `--toolsets`); do not widen `house` silently.

## Privacy

Audio stays in memory and is zeroed after decoding; nothing is written to disk. The log is one JSON
line per request: request id, peer, wake score, source, durations, STT quality, word count, Hermes
latency, model-call count, result. No words, unless `--debug` (stdout only).

### The voice session

The bridge only uses a Hermes session it created itself. On first use it creates `--session`
through the gateway with a frozen policy (mirror toolset only, at most 4 turns, no reasoning) and
records the stored session id in `--state-dir/voice-session.json`. An existing session with that
name that the bridge did not create is refused ("voice session was not created by this bridge"),
because its frozen policy cannot be read back and checked. To adopt a fresh session, end or rename
the old one in Hermes and let the bridge create it again.

Each turn must find the session idle.

**Limitation:** on expiry the bridge does not interrupt the gateway. `hermes -z` gives the bridge
no receipt or execution generation for the turn it submitted, and interrupting a guessed turn could
stop someone else's. Stopping the CLI process group does not stop work the gateway already
accepted. That work runs within the voice profile's own limits (at most 4 tool turns and its run
budget), and its tool effects can still complete, including a late card from the mirror tools
(which `--answer-by hermes` explicitly asks for). Only the bridge itself sends no card after expiry.
