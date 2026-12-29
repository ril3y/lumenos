# Developer channel: served directory layout (phase 1, UI)

Shared contract between `scripts/dev/dev-release.py` (writes it) and
`scripts/dev/serve-dev-channel.py` (serves it). Host-only tooling; nothing here
runs on the Mirror.

## On disk

```
<root>/                                   served root, owned by the publishing user
  .lumenos-dev-channel                    marker: {"schema":1} (hidden, never served)
  ui/
    current                               ASCII decimal revision + "\n" (never served)
    revisions/<N>/channel.json            signed channel, immutable once written
    revisions/<N>/channel.json.sig        SSHSIG over the exact channel.json bytes
    builds/<version>/lumenos-ui-<version>.manifest.json
    builds/<version>/lumenos-ui-<version>.tar.gz
```

- `<N>` is the developer metadata revision: canonical positive decimal, at most
  9007199254740991, no leading zeros.
- `<version>` is `X.Y.Z-dev.YYYYMMDD.N` (canonical decimal core, real UTC date,
  positive canonical sequence).
- Publication writes the build directory and `revisions/<N>/` first (each file
  through a temporary name and rename), then replaces `current` with one atomic
  rename. A failure before that rename leaves the previous revision in force.
- Nothing under `<root>` is ever deleted or overwritten by the tools: an existing
  version directory or revision directory with different bytes is refused, the
  same bytes are an idempotent no-op.
- Private keys, PKI, `.git`, logs and source trees never live under `<root>`.
- One publish at a time: the publisher holds an exclusive lock on `<root>` from
  reading `current` to replacing it, so a slower publish of a lower revision
  can never move `current` backwards. A second publish refuses while one runs.
- `<root>`, `ui/`, `ui/builds/` and `ui/revisions/` must be real directories
  owned by the publishing user and not writable by others. Every write and
  check is made through handles opened without following links; a planted
  link refuses the publish and nothing outside `<root>` is touched.
- A re-run or a resumed publish is a no-op only after the whole published set
  checks out: the revision directory holds exactly the same `channel.json` and
  a signature that verifies under the developer key, and the build directory
  holds exactly the same manifest and archive. Anything missing or different
  refuses; the tools never repair it.

## URL map

The server maps these exact paths and nothing else (GET and HEAD only):

| URL path | File |
|---|---|
| `/ui/channel.json` | `ui/revisions/<current>/channel.json` |
| `/ui/channel.json.sig` | `ui/revisions/<current>/channel.json.sig` |
| `/ui/builds/<version>/lumenos-ui-<version>.manifest.json` | same path under `<root>` |
| `/ui/builds/<version>/lumenos-ui-<version>.tar.gz` | same path under `<root>` |

`<version>` must be the same dev version in the directory and the file name.
Each request reads `current` on its own, so a channel body and signature fetched
across a publication can mismatch; the Mirror refuses such a pair and retries
later. The owner enters `https://<host>:<port>/ui/channel.json` as the channel
address. The Mirror only fetches payloads from that origin and the `/ui/`
directory, which is why builds live under `/ui/`.

## Serving

`scripts/dev/serve-dev-channel.py` serves the layout above over HTTPS only
(TLS 1.2+), as an unprivileged user. It needs only Python and the `openssl` CLI,
and never touches a system trust store.

```
# once: private CA + server certificate, outside any served root
python3 -I scripts/dev/serve-dev-channel.py init-pki --dir ~/.lumenos-dev-pki \
    --host 192.168.1.50 [--host mirror-dev.lan] [--days 825]
# show the CA fingerprint and PEM again
python3 -I scripts/dev/serve-dev-channel.py fingerprint --ca ~/.lumenos-dev-pki/ca.pem
# serve
python3 -I scripts/dev/serve-dev-channel.py serve --root <root> \
    --cert ~/.lumenos-dev-pki/server.pem --key ~/.lumenos-dev-pki/server.key \
    --bind 192.168.1.50 [--port 8443]
```

- `init-pki` creates `ca.key`, `ca.pem`, `server.key`, `server.pem` (ECDSA P-256)
  in a 0700 directory, keys 0600. The server certificate's SANs are exactly the
  `--host` values (IP SAN for literals, DNS SAN otherwise). It refuses existing
  PKI files and any directory inside a served root. It prints the CA fingerprint,
  lower-case hex SHA-256 of the DER certificate, for the owner to compare in
  the Mirror's settings, plus the channel URL to enter.
- `serve` refuses euid 0, a root without the marker, a certificate or key inside
  the root, and a key readable by group or others.
- Only the four URL shapes in the table are answered, GET and HEAD only, one
  request per connection, plain `200` with `Content-Length`, no redirects.
  Anything else is a short `400`/`404`/`405`/`431`/`505` with no listing and
  no echo of the path. Channel requests return `503` when `current` is missing,
  not canonical (`1`..`9007199254740991` plus one newline), or names a revision
  whose file is missing, unsafe or over budget. An over-budget build file is `500`.
- Files are opened component by component under a held root descriptor with
  `O_NOFOLLOW`, must be regular, and are sent from that descriptor. Budgets:
  channel 64 KiB, signature 8 KiB, manifest 1 MiB, archive 64 MiB.
- At most 8 concurrent connections (extra ones are closed), 20 s socket timeout
  and request-head deadline, 512-byte request line, 32 headers of at most
  1 KiB, 8 KiB head, no request bodies. One log line per request on stderr.
