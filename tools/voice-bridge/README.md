# LumenOS voice bridge

Turns a "hey lumen" utterance into an answer on the Mirror, fully local:

```
Mirror (wake word, captures request) --POST WAV--> voice-bridge.py on the house server
   faster-whisper STT (GPU) --> card "Asking Hermes..." --> hermes -z ... --continue house
   --> card "Hermes: <answer>" on the Mirror (Display API, typed text card, stage, glance)
```

Spec: `hermes-voice-handoff.md` (Option B, one `hermes -z` turn per request).

## Device contract

Identical to `tools/voice-bridge-stub.py`, so the device daemon needs no change:

| | |
|---|---|
| Request | `POST /utterance`, `Content-Type: audio/wav`, 16 kHz mono s16le, <= 8 s, <= 1 MiB |
| Headers | `X-Lumen-Request-Id` (16 lowercase hex), `X-Lumen-Wake-Score`, `X-Lumen-Source`, `Authorization: Bearer <token>` (when `--token-file`) |
| 202 | `{"status":"accepted","request_id":...}`; the answer arrives on the glass |
| 429 | `{"error":"busy"}`: one request at a time; nothing is shown |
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
- Otherwise show **Asking Hermes...** with "You said: ..." immediately, then run one Hermes turn
  with a prompt that says the request came by voice from the Mirror, the user is standing at it,
  the local time, and to answer in 1-3 short sentences.
- `--answer-by bridge` (default): Hermes is told not to call `show`; the bridge shows its reply in
  a card titled **Hermes** with "You said: ...". `--answer-by hermes`: Hermes calls the `mirror`
  `show` tool itself; if the usage report shows only one model call (no tool call) the bridge shows
  the text. Bridge mode was chosen as default: about 5-11 s per answer and always visible, against
  about 36 s (3 model calls) and no way to confirm the card from `/v1/state`.
- Failure or timeout shows **Hermes didn't answer** with a short reason.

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
