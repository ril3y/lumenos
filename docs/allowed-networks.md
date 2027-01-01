# Allowed networks

The owner can add or remove one local IP address or CIDR at a time. This list limits who can reach the HTTPS control API, including agents. Sign-in and agent permissions still apply. The change leaves the bind address, port, certificate, firewall and VPN alone.

GET /owner/networks requires the owner session and same origin. It returns networks (canonical CIDRs), protected (all CIDRs covering the peer), peer (socket IP) and revision (SHA-256 of the configuration bytes). POST /owner/networks accepts exactly op (add or remove), network, revision and password. It requires Origin, CSRF, a fresh owner password check against the current session and rate limiting. The peer always comes from the transport. Never accept a forwarded address. Preserve every entry matching that peer on removal. Reject stale revisions, duplicates, noncanonical ranges with host bits, scopes and anything outside config_policy.networks. Limit the list to 16 entries. Audit intent before dispatch and the outcome afterwards without credentials.

A root socket helper accepts only the control UID and a bounded single operation. It rechecks the revision, peer and full configuration under a lock and replaces only networks in /etc/lumenos/control.json using a same-directory temporary file, fsync, rename and directory fsync. Keep root ownership and the provisioned 0644 mode. Reject unsafe paths and changed files. No password crosses this socket.

Apply changes live so an owner cannot be stranded by restarting control during the response. The HTTPS boundary checks the trusted file for changes before admission and a periodic check closes connections from removed peers, including live streams. Reject an unreadable or invalid policy. A restart reads the same file. After any ambiguous save the page reads back the active list before enabling changes.

Before release test an existing VPN client, a second client losing access, active stream closure, the sandboxed helper and persistence across a control restart. No changes to a running Mirror are part of source review.
