# LumenOS voice bridge

Turns a "hey lumen" utterance into an answer on the Mirror, fully local:

```
Mirror (wake word, voice modal, captures request) --POST WAV, X-Lumen-Wait: 1--> voice-bridge.py
   faster-whisper STT (GPU) --> hermes -z ... --continue house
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
| 200 (wait) | when done, within 90 s: `{"status":"answered"\|"not_understood"\|"busy"\|"error","request_id","transcript"(<=300),"reason"(<=120)}`. Past 88 s: `error` "still working"; the answer card still appears when Hermes finishes |
| 202 (no wait) | `{"status":"accepted","request_id":...}`; the answer arrives on the glass |
| 429 (no wait) | `{"error":"busy"}`: one request at a time; nothing is shown (wait mode: 200 `busy`) |
| 400/401/404/413/415/422 | as the stub (bad id, token, path, length, type, format) |
| `GET /health` | `{"status":"ok","busy":bool,"stt":...}` |

## Run

```
python3 -m venv /fast-pool/projects/lumenos-voice-bridge/venv
/fast-pool/projects/lumenos-voice-bridge/venv/bin/pip install -r tools/voice-bridge/requirements.txt
/fast-pool/projects/lumenos-voice-bridge/venv/bin/python -I tools/voice-bridge/voice-bridge.py           # 127.0.0.1:8790
/fast-pool/projects/lumenos-voice-bridge/venv/bin/python -I tools/voice-bridge/voice-bridge.py --debug   # prints transcripts (supervised tests only)
```

Options: `--bind/--port/--path`, `--token-file`, `--mirror-config` (Display API client config; the
token file is read in place, never copied or logged), `--stt-model small.en`, `--gpu 0` (keep STT
off the LLM GPU), `--stt-device cpu` (int8), `--session house`, `--toolsets mirror`,
`--hermes-timeout 120`, `--answer-by bridge|hermes`, `--dry-run-cards`.

The `small.en` model downloads on first start (Hugging Face cache) and then loads in about 1.5 s.
If CUDA is unavailable it falls back to CPU int8.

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
VOICE_BRIDGE_ARGS=--gpu 0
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
turn fails closed if the `house` session was ever created with more tools. `-c NAME
--create-if-missing` creates the session *without* the toolset limit, so the bridge creates a
missing session with a plain limited `hermes -z -t mirror` turn and renames it to `house`.
Hermes runs in `~/.lumenos-voice-bridge` (fixed session workspace, no stray `AGENTS.md`).

To give voice more tools later (for example a Hubitat MCP), start a new session with the new
toolset list on purpose (`--session` / `--toolsets`); do not widen `house` silently.

## Privacy

Audio stays in memory and is zeroed after decoding; nothing is written to disk. The log is one JSON
line per request: request id, peer, wake score, source, durations, STT quality, word count, Hermes
latency, model-call count, result. No words, unless `--debug` (stdout only).
