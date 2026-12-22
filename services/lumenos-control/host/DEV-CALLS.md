# Riley-present dev calls

Run only after the reviewed control service + API-2 kiosk are installed on the
dev Mirror with Riley's OK. This work has not installed them. On the owner HTTPS
page create a **dedicated demo key** with cards:write and state:read. Save the
one-time key in a mode-0600 file and export/copy the certificate through the
verified fingerprint channel. Keep TLS verification enabled.

Create a mode-0600 client JSON file with absolute file paths:

```json
{"schema":1,"base_url":"https://mirror.local:8443","token_file":"/home/USER/.config/lumenos/demo.token","ca_file":"/home/USER/.config/lumenos/mirror.cert.pem"}
```

Using the already reviewed standalone MCP environment (no Hermes registration or
LLM invocation required):

```sh
/ABS/MCP-VENV/bin/python /ABS/lumenos/services/lumenos-control/host/demo-display.py --config /home/USER/.config/lumenos/demo.json --mode both --pause 3
```

The script makes real curl calls, then actual SDK stdio MCP tool calls against
the same HTTPS API. It checks the kiosk heartbeat first. Expect a short card,
a **clearly labeled sample** headline list with a QR link, and a toast; the
headline card is then cleared. Ambient clock/weather stay visible. Several
cards may stack; oldest cards are evicted if they do not fit. It prints the actual
accepted route/tool responses, including normalized placement. Riley should
confirm the visible result: an accepted response is not rendering evidence.

Full takeover is excluded by default. To explicitly test it, add
`--include-stage`; the script shows and then clears an explicit Stage card.
`--mode curl` works without the MCP dependency; `--mode mcp` uses only the tools.
Both modes cover show, notify, clear and state. No actual headlines/emails are
fetched; agents supply those separately. No video, sound, root/device operation,
settings mutation, SSH or Hermes config change is performed.

curl receives Authorization through stdin config, not argv/env/temp files. Its
user curlrc and proxy environment are disabled; DNS is pinned to a checked LAN
address for that call and the configured certificate/hostname remain verified.
The token is never printed. Revoke the demo key on the owner page afterwards.

Flag semantics are documented in the [curl manual](https://curl.se/docs/manpage.html).
