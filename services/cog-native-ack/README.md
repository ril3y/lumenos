# Cog renderer receipt transport prototype

This is disabled source, not native ownership or a qualified browser package.
No current image, launcher, HTTP ACK route, registrar, service or custody provider
is changed. The Meson option `native_renderer_ack` defaults to false. Enabling
that build option merely permits the explicit `--native-renderer-ack` engineering
flag. Neither option grants authority or advertises a capability.

The patch targets Cog 0.18.4 and WPE WebKit **2.48.3 API 2.0**. `build-dependencies.json`
pins the exact downloaded Debian packages and authenticated index hashes. The
upstream archive hash is checked by `scripts/prepare-cog-native-ack.py`; no upstream
tar or replacement Cog binary ships in this repository. The original Cog source
and Debian packaging hashes were independently matched to Debian trixie's signed
source index. The patch and new source are MIT licensed.

## Page and lifecycle

The only accepted page is exactly:

```
http://127.0.0.1:8080/ui/lumenos-ui/?kiosk=1&input=native
```

One named isolated world, `lumenos-renderer-receipts`, registers the
`rendererReceipt` handler in that same world. Its user script is TOP_FRAME only,
with an allow-list plus an exact URI check. It listens to the fixed DOM event
`lumenos-renderer-ack`. The detail must be a JSON **string**, not an object. There
is no `window.postMessage` listener or general native method. A 32-hex public
navigation binding is generated natively and embedded in that document's script;
its ArrayBuffer is exactly those 32 ASCII bytes followed by the ACK JSON bytes.
The challenge never enters JS. The script bounds both character and encoded byte
length, and native code obtains ArrayBuffer size **before** requesting its data.

After the initial load and handshake, the isolated script waits two animation
callbacks before forwarding new events. That is only a fresh transport barrier:
it does **not** prove pixels, Wayland presentation or an epoch-to-buffer relation.
Actual WebKit isolated-world DOM-event delivery and ArrayBuffer IPC still require
real browser tests. The host JS model and real JSC callback tests do not cover
those behaviors.

Any later load, redirect, URI notification (including history/hash), external
GApplication navigation/reload, WebProcess termination, load failure or view
replacement permanently withdraws this bridge until the managed Cog restarts.
Popups and subsequent navigation decisions are refused. A new connection is never
allowed to relabel an old queued callback. There is no reconnect or HTTP fallback.
Legacy UI compatibility remains a prerequisite: existing UI versions use fetch
ACKs and do not dispatch this event; no native capability may be enabled until a
trusted compatibility design and tests exist.

The actual post-exec `main` sets and checks `PR_SET_DUMPABLE=0` before module loading
or WebKit construction. It creates a CLOEXEC/nonblocking descriptor and completes
the bounded handshake using GLib events before any WebKit object is constructed.
Automation, a web-extension directory, custom URI handlers/configuration, TLS
bypass and developer extras refuse the managed flag. Inspector-related environment
variables refuse it too. These checks are not a substitute for the required
image-enforced Yama >=2, qualified WebProcess restrictions or pinned managed unit.

## Native socket protocol

Fixed endpoint: `/run/lumenos-renderer-ack`, AF_UNIX SOCK_STREAM. `/run` must be an
actual root-owned 0755 directory; the socket an actual root:mirror 0660 socket.
The client verifies the socket and peer UID 0. This verifies the systemd/root
listener creator, **not the executable servicing it**. The future server must
admit the actual Cog PID/starttime/exe dev+inode, boot, kiosk unit InvocationID,
launch generation and bridge instance through the separate root registrar. No
caller PID, executable path, CLI claim or JS value is registration evidence.

Each frame is a four-byte unsigned big-endian byte count followed by exact UTF-8
JSON. Maximum JSON frame: 2048 bytes. The bounded client accepts ASCII vocabulary
only; receipt identifiers do not require escapes or Unicode normalization. ACK
body maximum: 1024 bytes. Unknown/duplicate fields, floats, negative numbers,
booleans in integer fields, leading-zero integers and invalid nested cards refuse.
The queue is at most eight frames and 16384 bytes including length prefixes.

Hello (only these fields):

```json
{"type":"renderer-hello","schema":1,"bridge_instance":"<32 lower hex>"}
```

Exactly one challenge follows (only these fields):

```json
{"type":"renderer-challenge","schema":1,"boot":"<lowercase UUID>","control_generation":"<32 lower hex>","launch_generation":"<32 lower hex>","bridge_instance":"<matching hello>","nonce":"<32 lower hex>"}
```

An ACK echoes that fixed connection context, with native creation time and counter:

```json
{"type":"renderer-ack","schema":1,"boot":"<UUID>","control_generation":"<hex>","launch_generation":"<hex>","bridge_instance":"<hex>","nonce":"<hex>","navigation_generation":"<public native hex>","counter":1,"created_ns":123,"ack":{"indicator_seq":1,"voice_seq":2,"indicator":"shown","voice":"cleared"}}
```

`counter` is 1..2^53-1 and strictly increasing. `created_ns` is CLOCK_MONOTONIC
nanoseconds, never JS time. The server must enforce the same context, counter and
age bounds, plus the existing exact sequence/epoch/custody checks. Authentication
is kernel peer identity plus root registration; the nonce is replay context only.
`ack` has exactly the four existing required fields, optional `epoch` (32 lower
hex), and optional `card` with exactly `publisher`, `id`, `revision`, `generation`
and `state:"shown"`. Sequences/revision are safe integers; revision is positive.
Surface values are `shown`, `cleared` or `hidden`; IDs use [A-Za-z0-9_-]{1,64}.

Connect+hello+challenge has one 500 ms absolute budget. Every queued ACK expires
500 ms after its native creation. One event-loop turn performs at most eight
nonblocking sends and one bounded recvmsg. Queue overflow, timeout, wrong peer,
protocol failure, attached descriptors, EOF, post-challenge server bytes or a failed
send closes and wipes the connection. Descriptor passing is never supported.
The socket is SOCK_CLOEXEC before WebKit child creation; no secrets are placed in
argv, environment, URI, JS, HTTP or logs.

## Reproducible source/build checks

Use a **workspace-only extracted** SDK with the pinned `.deb` contents; never
install these packages globally. Its `.pc` prefixes must point to that private
prefix. The build driver validates the pinned WPE/libwpe/fdo/libsoup versions and
Meson 1.7.0, records actual header/output hashes and never executes Cog:

```
python3 scripts/build-cog-native-ack.py \
  --source-archive /path/to/cog_0.18.4.orig.tar.xz \
  --sdk-prefix /path/to/private/prefix --output /path/to/NEW-build-directory
LUMENOS_COG_TEST_SDK=/path/to/private/prefix \
  python3 -m unittest discover -s tests -p test_cog_native_ack.py -v
```

The C wire/client tests use synthetic socketpairs. `wpe-callback-model.c` links the
actual WPE/JSC API but wraps WebView calls; it never constructs a WebView and is a
callback lifecycle model only. It checks array-size-before-data and old-document
rejection without claiming isolated-world IPC. `isolated-world.mjs` is a JS logic
model. Real same-UID impersonation/PID/starttime/cgroup/boot/launch negatives belong
to the future registrar tests; no stub registrar is supplied here.

Remaining gates: actual image and ARM ABI, world/frame/navigation/structured-clone
behavior, old UI compatibility, root registrar and listener/service credentials,
Yama/exec window and WebProcess isolation, registered compositor Wayland peer
PID/starttime/executable/launch binding, actual Cog buffer-to-JS epoch correlation,
Weston scene/presentation join, restore and hardware qualification. No successful
transport alone can produce `SoftwareOwnership`.


## Required Wayland and browser activation gates (A4)

Every Cog and native-player Wayland connection must bind the registered
compositor's kernel peer PID/starttime, launch generation and the root registrar's
post-exec executable dev/inode check. A socket pathname or UID does not identify
the compositor. An occupied unregistered endpoint, connection loss, compositor
restart or stale registration invalidates proof. Only isolated synthetic endpoints
may be used for host negatives; a live display must not be impersonated. This
Wayland binding is **not supplied by this control-transport prototype**.

The exact user-script allow-list includes a port and query. Actual WebKit URL-pattern
matching, isolated-world DOM events, frame rejection and ArrayBuffer IPC must all
be tested in a real browser; the host models do not settle them. The terminal
navigation/reload choice also needs a reviewed restoring-timeout/restart policy
before activation. This prototype never recovers a positive receipt by silently
reusing an old document or falling back to HTTP.
