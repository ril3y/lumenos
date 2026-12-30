# Page server isolation (A1 source candidate)

The page server runs as `lumenos-web`, a dedicated nologin account. Cog and the
wakeword/display-state adapter retain their existing roles. This change does not
make HTTP renderer acknowledgements authentic, advertise native acknowledgement
support, enable stage/camera, install a registrar, or alter Yama. Those remain
separate prerequisites.

`lumenos-web.socket` is a root-created, systemd-held TCP listener at
127.0.0.1:8080. It is enabled in sockets.target and is not tied to the web service's
lifetime. The service requires exactly one named activation fd, the current
LISTEN_PID, AF_INET/TCP, a listening socket, that exact address and a socket inode
owned by uid 0. It owns a CLOEXEC duplicate and closes the exec-inherited fd.
Missing or malformed activation fails startup; there is no bind fallback.
Socket TriggerLimitBurst=0 and service StartLimitIntervalSec=0 prevent systemd
trigger/start limiting from failing the retained listener under client load or
repeated child failures. The
socket remains held while only the service restarts. Host tests demonstrate the
adoption and restart mechanics, not systemd's target-image credentials.

The fixed private control socket moves to
`/run/lumenos-kiosk-proxy/kiosk.sock`. Root tmpfiles creates its parent as
2750 lumenos-control:lumenos-web; control verifies the parent and binds a 0660
socket there. Only the exact lumenos-web uid is admitted by the private HTTP
middleware. The old default `/run/lumenos-control/kiosk.sock` in a persisted
control.json is projected to the new path in memory. New bootstrap configs deliberately keep the legacy field value too, so an older
root still binds the default its old web proxy expects after rollback. The new
runtime never rewrites that stored value. Other configured paths are refused. Control's own runtime remains 0750 and its state remains 0700; web is
never a member of lumenos-control. The historical mirror membership in control
is retained for pre-A1 rollback roots only; the current socket checks exact web
UID and does not admit mirror through group membership.

`lumenos-media-proxy` grants directory traversal/socket connection only. The web
service gets that supplementary group, and checks that it has no other
supplementary roles. The media manager still runs as mirror; its primary group
is the proxy group and its prior mirror group and video/render/audio access are explicitly retained. The cap-less
root apps helper uses the proxy group for traversal. Existing root/mirror media
protocol roles are retained. Exact web uid gets only status, start of demo-video
or chime with no additional fields, and stop when the manager's current run is
one of those demos (or idle). The decision and stop execute in the same manager
request turn. Web cannot stop an app/native/other run, renew leases, submit
stages/overlays or name arbitrary assets.

The web receipt pins the socket and sysusers declaration alongside the server
and services. Full builds create the accounts using sysusers. An unconditional lumenos-page-accounts job runs the two exact declarations before
tmpfiles, firstboot, web, control and media; it creates the new account against
the A/B shared /etc on an upgrade even when the general sysusers job skips its
ConditionNeedsUpdate check. Existing colliding accounts fail web startup.

The initial A1 migration requires a full image build: runtime-only derivation
does not replace the control component. Derivation refuses an old parent control
runtime/config/bootstrap, coupled units or absent proxy tmpfiles declaration
and validates the normal complete control receipt before changing its extracted
root. Once the parent already contains the coupled
A1 control sources, derivation refreshes the web receipt, socket/account units and
offline sysusers databases normally. This guard deliberately avoids producing a
new web server alongside an old private-control peer policy.
Scalar feed paths remain readable through their existing 0755/0644 runtime
layout; static asset hash validation, component health and fixed proxies remain.

## Required image gate before merge or activation

Host tests cannot qualify NSS, socket inode ownership, persisted /etc bootstrap,
setgid tmpfiles behavior or the complete service sandbox on the real image.
Before merging this active service change, boot a newly built image with both a
fresh /etc and an upgraded persisted /etc, and record:

- distinct mirror/control/web uid/gid; nologin web; web supplementary group only
  media-proxy; no mirror/control membership;
- the actual root-owned systemd TCP fd, fixed address and name, successful strict
  adoption, and the same listener surviving two web restarts with no rebind; then bounded client
  floods plus repeated killed/failed web starts exceeding the default trigger and
  start bursts, with the socket still active, its inode still held by PID1/uid0,
  and an unrelated unprivileged UID continuously unable to bind 8080;
- fixed control socket directory/socket owner/group/modes, successful web private
  feed and refused mirror/unrelated peer; wakeword's existing adapter unchanged;
- health, static/feed reads and fixed demo start/stop; web refusal to stop an app
  or native run; root helper and legacy mirror media access still working;
- no native capability or positive presentation proof introduced by this change.

Account setup edits account databases only; it never rewrites a firstboot guard,
control config, unit or enable link at runtime. Image enable links belong to Wants
collections. If such a link survives an /etc rollback while its target is absent
in an older root, it must remain an unavailable unit: there is no alternate user,
listener or private socket path fallback. The old-root firstboot fixture has no
new required unit. The actual rollback-image gate must still check dangling link
handling, old firstboot/owner availability and absence of fallback credentials.

No host account, systemd unit or device has been activated by the source tests.
