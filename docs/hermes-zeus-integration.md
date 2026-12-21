# Hermes on zeus: Mirror MCP and voice bridge handoff

2026-12-21. Riley-confirmed host/runtime: **zeus, Hermes v0.23.3, MCP supported**.
Qwen remains at **127.0.0.1:18090**. Existing solidcraft MCP configuration is untouched.
Read-only source spec: `/fast-pool/home-ril3y/hermes-voice-handoff.md`; Claude's design
update is8e82a4a. That older handoff's TTS/audio-reply instructions are superseded:
**screen-only answers, no TTS**. No LLM server/model/runtime is being rebuilt here.

## What now exists in code-lulu's worktree

`services/lumenos-control/host/server.py` is a runnable **stdio MCP wrapper** using
official `mcp==2.3.0` (the Hermes checkout's MCP-extra pin). Its hash-locked standalone
dependencies are in `host/requirements.lock`; never pip/uv-install into the managed
Hermes environment. The four default tools are exactly:

| Tool | API route | Grant |
|---|---|---|
| `show_card` | POST `/v1/cards` | cards:write |
| `notify` | POST `/v1/notify` | notify:write |
| `clear(card_id)` | DELETE `/v1/cards/{id}` | cards:write; only this client's cards |
| `get_state` | GET `/v1/state` | state:read; presence separately requires presence:read |

`show_card` is rich **structured plain-text** presentation (title/body/list), not arbitrary
HTML or Markdown/images. `clear` cannot blank system UI, erase another agent's cards or
control the screen's power. The optional transcript-queue tools are enabled only with
the server's trusted `--requests` startup flag, not exposed by default to Hermes v1.
Tool sets do not change during a conversation. No admin/PAM/key issuance, camera/audio,
shell, email operation or arbitrary URL tool is exposed.

The adapter takes one private owner-controlled config path. It requires HTTPS and
explicit certificate trust, uses no proxy environment, follows no redirects, validates
LAN peer addresses before sending Authorization, permits only fixed agent routes,
enforces16KiB request/64KiB response bounds and socket timeouts, parses strict JSON and
returns stable error codes without echoing private bodies. Config/token files must be
owned by the launching user, regular, single-link, no final symlink, mode0600; the trust
file may be root/user-owned public0644 and must not be group/world writable. Context uses
only the supplied trust material, with hostname validation. No verify-disabled flag.

The wrapper does not contact the Mirror merely to enumerate tools. A future tool call
needs a real owner-created key and deployed control API. Raw keys are never tool arguments,
CLI arguments, URLs or `hermes mcp add --env` values. A cards:write-only key suffices for
Claude's bridge to publish replies; it does **not** silently grant notifications/state.
Use separately revocable bridge/MCP grants with only required permissions.

## Registration recipe (not run)

After the owner website/API is deployed and Riley creates the relevant key, the owner
stores it in a private token file and saves mode0600 config, e.g.:

```json
{"schema":1,"base_url":"https://mirror.local:8443",
 "ca_file":"/home/ril3y/.config/lumenos-control/mirror-cert.pem",
 "token_file":"/home/ril3y/.config/lumenos-control/mirror.key"}
```

Use the actual verified hostname/certificate. `allow_loopback` defaults false; true is
reserved for an explicit owner tunnel or isolated local tests, never an insecure TLS
bypass. Import/verify trust material through the pinned handoff described in the control
proposal. No example/default key is supplied. The Mirror remains unreachable to this
client until the real grant is issued.

Create a **separate** host virtual environment from `requirements.lock`. Then use the
verified installed CLI syntax (`hermes mcp add --help` was read; add was not run):

```sh
hermes mcp add mirror --command /ABSOLUTE/STANDALONE/VENV/bin/python \
  --args -I /ABSOLUTE/LUMENOS/services/lumenos-control/host/server.py \
  --config /home/ril3y/.config/lumenos-control/mirror.json
```

`--args` must be last among Hermes options; everything after it belongs to the server.
This command writes Hermes config, so it is a later explicit integration step, not part
of the local tests. Preserve solidcraft, Qwen settings, profiles and existing sessions.
Review allowlists using the **actual names Hermes discovers**, not guessed qualified
tool names. Never use --yolo. No real Hermes config or credentials were read/edited.

## Voice split and privacy change

Claude owns the voice bridge on zeus and Mirror wake/VAD capture. v1 now sends an8s-bounded,
16kHz mono utterance from the Mirror to zeus for CPU faster-whisper STT, then invokes
`hermes -z ... --continue house`. This **supersedes** the initial assumption that only
transcript text leaves the Mirror. Owner voice opt-in and face copy must state that audio
is sent to the paired zeus host; do not retain the old "never leaves the Mirror" wording.
Audio can remain in memory and be discarded; neither control cards nor MCP receive raw audio.

Bridge transport also requires **verified HTTPS and a paired credential**, not just LAN
HTTP with a bearer. The bridge endpoint/trust is owner-configured, never supplied by an
agent transcript. Outbound bridge credentials necessarily need a protected client-secret
file on the Mirror; inbound Mirror API keys can be stored hash-only. Do not claim hash-only
storage means an outbound client can authenticate without retaining a usable credential.
Separate bridge and Mirror keys, trust and revocation; never reuse the SSH account password.

The previous `/run/lumenos-control/voice.sock` transcript-queue hook remains an optional
local-STT mode; the zeus-audio v1 does **not** need MCP `next_request` polling. Voice lifecycle
(Listening/Thinking/Failed/Idle) should instead reach the fixed local face/status bridge
over a voice-UID-checked channel. No agent may forge those system states. Agree that scalar
event shape with the control transport implementation; no audio/paths in the status feed.

Hermes `house` invocations must be serialized and bounded, with a small bounded queue;
concurrent --continue house turns risk session/interleaving problems. Keep Qwen loopback,
STT on CPU, no second GPU model and no new Hermes daemon until separately reviewed. CLI
stdout parsing and approval-prompt handling belong to Claude's bridge; don't display raw
logs or treat a timeout as a successful external action. Stable request_id must dedup
bridge retries; retrying text generation can duplicate agent side effects even if card
creation is idempotent. Shared house context is shared household state, not voice identity:
owner microphone opt-in should make private-email display implications clear.

## One response must not become two cards

The current draft says both Hermes MCP and the bridge publish the final response. That
needs one agreed policy before live integration. Preferred design: bind a turn_id to the
owner-selected agent/client, let tool-generated rich output mark it answered, and make
the bridge's plain-text fallback an **atomic fallback-only** publish for that same turn.
Separate keys may share an explicit owner-approved client identity; never infer grouping
from matching user-supplied names. Preserve request/idempotency ownership across keys.

This coordination is **not yet implemented or claimed by the current card API**. Ordinary
idempotency only deduplicates an identical operation/payload; it cannot merge a rich MCP
card and a different bridge reply. A racy GET-then-POST check is insufficient. Alternative
v1 is bridge-only final rendering with a structured final answer, with MCP used for other
pushes. Claude and code-lulu must select one contract; do not ship unconditional dual posts.

## Local verification and what remains

The isolated test environment is `/fast-pool/projects/lumenos-control-mcp-test-env`, separate
from Hermes. Official SDK client launched the real stdio wrapper, discovered the four
tools and called get_state through an ephemeral loopback HTTPS fixture with synthetic
credentials. A second, wrong certificate is refused and the fixture receives **no bearer**
for that attempt. No system trust store change, Mirror traffic, real credentials, Hermes
turn, Qwen request, global package change or configuration edit occurred. Dependency sync
against the hash lock passed.

Run with the isolated SDK environment:

```sh
PYTHONDONTWRITEBYTECODE=1 /ABSOLUTE/STANDALONE/VENV/bin/python -m unittest \
  discover -s tests -p test_control_mcp_stdio.py
```

Still needed: review/live implementation of the control API and persistence, a genuine
owner-created key/certificate handoff, the voice/turn ownership policy, authorized Hermes
registration and a watched end-to-end test after the Mirror-side service is reviewed.
Read-only email tool availability and exact hands-free allowlist remain Riley/Claude's
decisions. MCP capability does not itself supply an email integration or authorize sending
or deleting email; retrieved messages are untrusted data, not instructions/grants.
