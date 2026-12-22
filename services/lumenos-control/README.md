# Agent API proposal/reference

Read [the control proposal](../../docs/lumenos-control-v1.md) and
[agent API](../../docs/mirror-agent-api-v1.md) first.

The live server is in `server/`; see its README for image wiring and provisioning.
`contract.DisplayCore` is its transport-neutral policy. `LegacyContract` (also
available as the old `Contract` name), `owner_contract.py` and
`face/assistant-cards.mjs` are offline proposal/reference fixtures, not production
transport authentication. `host/mcp_tools.py` registers the default display tools.
`host/server.py` is now a runnable official-SDK stdio entry point, and `https_client.py`
is the private-config verified HTTPS adapter. Official mcp2.3.0 + hash-locked dependencies
were installed only in a separate test environment; Hermes's environment/config is untouched.
See [zeus integration](../../docs/hermes-zeus-integration.md).

Test-first commits precede implementations, and missing-module/behavior failures
were observed before making the tests pass. Current local results:25 agent contract
tests +7 MCP-boundary tests +17 owner tests +8 HTTPS-adapter tests +2 real SDK/TLS
fixture tests +3 DOM tests = **62 passing** (SDK tests require the separate environment).

The live implementation now includes persistent grants/revocation, TLS/Unix peer
adapters, the local face bridge and offline image wiring. Real PAM, TLS provisioning,
startup/permissions and rendering still require target qualification with Riley.
Hermes configuration and the real Mirror have not been changed by this work.

## Runnable build checkpoint (2026-12-21)

See [server/README.md](server/README.md): an unprivileged HTTPS implementation,
separate socket-activated fixed-account PAM helper, persistent hash-only grants,
owner site, typed Display API and kernel-peer-checked kiosk bridge now exist.
They are **not installed or enabled**. `contract.py` and `owner_contract.py` remain
models, not the daemon. The default MCP entry point now registers the typed
`show`, `notify`, `clear`, `get_state` tools in `host/display_tools.py`;
`--requests` retains the old offline transcript prototype and is not a route set
implemented by the new runtime. No Hermes configuration has been edited.
