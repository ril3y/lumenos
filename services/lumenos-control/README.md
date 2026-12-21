# Agent API proposal/reference

Read [the control proposal](../../docs/lumenos-control-v1.md) and
[agent API](../../docs/mirror-agent-api-v1.md) first.

This directory is **not packaged or enabled**. `owner_contract.py` models owner
sessions/CSRF and intent-bound writes with injected fake PAM/writer adapters;
it never calls real PAM or writes an account/config file. `contract.py` is a volatile offline
model of proposed authorization, card and transcript semantics; it accepts injected
peer UIDs and does not authenticate a real socket. `face/assistant-cards.mjs` is a
literal DOM rendering reference. `host/mcp_tools.py` registers seven fixed tools on
an SDK-shaped server with an injected HTTPS client; it does not implement HTTP/TLS
or claim MCP interoperability. No third-party dependencies were installed.

Test-first commits precede implementations, and missing-module/behavior failures
were observed before making the tests pass. Current local results:25 agent contract
tests +6 MCP-boundary tests +17 owner tests +3 DOM tests = **51 passing**.

Production implementation still needs persistent grants/revocation and pairing,
verified TLS/Unix peer transports, actual SDK and Hermes host integration, global
and peer rate limits, local face bridge, keyed/focus-preserving face updates and
TTL scheduler, visual/accessibility tests, and a reviewed image/package contract.
The model's per-client rate limit is not a substitute for transport resource bounds.
Do not deploy the model or treat an arbitrary `peer_uid` parameter as proof of identity.
