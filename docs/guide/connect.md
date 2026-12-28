# Connect

Connect has everything an AI agent needs to learn your Mirror. None of it is secret: these documents are public on your network and hold no keys.

![Connect page](../images/owner/connect.png)

## Connect an agent

1. Create a key for the agent in [Agents](agents.md).
2. Point the agent at the **Mirror skill**. It explains the tools, limits, privacy rules and card formats.
3. Give the agent the **Connection details** from this page.
4. Save the one-time key in the agent's private token file. Save the Mirror's certificate in the file named by `ca_file`.

Never turn off TLS verification in the agent. Check the certificate against the **Certificate SHA-256** shown here.

## Documents

| Link | Address | What it is |
| --- | --- | --- |
| Mirror skill | `/agent/skill.md` | Instructions an agent reads to use the Mirror. |
| OpenAPI 3.1 | `/openapi.json` | Every route and the display schema, machine-readable. |
| Guide for agents | `/agent/` | A short page on keys, certificates and approval. |

## Connection details

- **API**: the base address for agent requests, for example `https://192.168.1.196:8443/v1`.
- **Certificate SHA-256**: the Mirror's certificate fingerprint.
- **MCP client config**: a settings file for MCP clients. Replace the `/ABSOLUTE/PATH/` parts with real paths and save it with mode `0600`.
- **Hermes registration**: the command to add the Mirror to a Hermes agent host.
