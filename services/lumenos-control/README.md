# Agent API proposal/reference

Read [the control proposal](../../docs/lumenos-control-v1.md) and
[agent API](../../docs/mirror-agent-api-v1.md) first.

This directory is **not packaged or enabled**. `owner_contract.py` models owner
sessions/CSRF and intent-bound writes with injected fake PAM/writer adapters;
it never calls real PAM or writes an account/config file. `contract.py` is a volatile offline
model of proposed authorization, card and transcript semantics; it accepts injected
peer UIDs and does not authenticate a real socket. `face/assistant-cards.mjs` is a
literal DOM rendering reference. `host/mcp_tools.py` registers four default display tools (three optional request tools).
`host/server.py` is now a runnable official-SDK stdio entry point, and `https_client.py`
is the private-config verified HTTPS adapter. Official mcp2.3.0 + hash-locked dependencies
were installed only in a separate test environment; Hermes's environment/config is untouched.
See [zeus integration](../../docs/hermes-zeus-integration.md).

Test-first commits precede implementations, and missing-module/behavior failures
were observed before making the tests pass. Current local results:25 agent contract
tests +7 MCP-boundary tests +17 owner tests +8 HTTPS-adapter tests +2 real SDK/TLS
fixture tests +3 DOM tests = **62 passing** (SDK tests require the separate environment).

Production implementation still needs persistent grants/revocation and pairing,
verified Mirror TLS/Unix peer transports and actual Hermes registration, global
and peer rate limits, local face bridge, keyed/focus-preserving face updates and
TTL scheduler, visual/accessibility tests, and a reviewed image/package contract.
The model's per-client rate limit is not a substitute for transport resource bounds.
Do not deploy the model or treat an arbitrary `peer_uid` parameter as proof of identity.
