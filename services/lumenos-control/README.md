# Agent API proposal/reference

Read [the API proposal](../../docs/mirror-agent-api-v1.md) first.

This directory is **not packaged or enabled**. `contract.py` is a volatile offline
model of proposed authorization, card and transcript semantics; it accepts injected
peer UIDs and does not authenticate a real socket. `face/assistant-cards.mjs` is a
literal DOM rendering reference. `host/mcp_tools.py` registers seven fixed tools on
an SDK-shaped server with an injected HTTPS client; it does not implement HTTP/TLS
or claim MCP interoperability. No third-party dependencies were installed.

Test-first commits precede implementations, and missing-module/behavior failures
were observed before making the tests pass. Current local results:25 core contract
tests +6 MCP-boundary tests +3 DOM tests = **34 passing**.

Production implementation still needs persistent grants/revocation and pairing,
verified TLS/Unix peer transports, actual SDK and Hermes host integration, global
and peer rate limits, local face bridge, keyed/focus-preserving face updates and
TTL scheduler, visual/accessibility tests, and a reviewed image/package contract.
The model's per-client rate limit is not a substitute for transport resource bounds.
Do not deploy the model or treat an arbitrary `peer_uid` parameter as proof of identity.
