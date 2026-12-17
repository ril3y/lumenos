# Source-built web kiosk image

The manual deployment inventory is captured by `image/prepare-web-kiosk.py`, not a
copy of a running unit's home directory. The image builder now selects the real
Cog/WPE web face. The unreleased Qt artifact remains separate and is not enabled
as a competing kiosk client.

## Composition

`image/required-web-packages.txt` is mandatory alongside the GPU/media manifests.
Missing packages fail by name; installed ARM64 versions are recorded in
`image-web-packages.json`. These come from the existing immutable Debian snapshot,
not a live `apt upgrade`. The staged-root checker inspects Cog, its Wayland module,
WPE WebProcess, bwrap, setpriv, wayland-info, Python GI and Gst/GstVideo typelibs as
files. It does not run a GPU or target interpreter.

The UI files (HTML/CSS/JS, app modules, logos and the Python feeders) are no
longer copied from this tree. They come from the pinned lumenos-ui release,
installed at `/opt/lumenos/ui/<version>` with a `current` link (see
[ui-image-integration.md](ui-image-integration.md)). This packager installs the
image side: the server, launcher, units, config and the on-device updater.
`/home/mirror/lumenos` is a compatibility symlink to `/opt/lumenos/ui/current/www`,
the root-owned release tree, rather than a writable executable deployment. No
test fixtures, sample JSON, credentials, per-unit vendor firmware, model weights
or operator files are copied. The presence diagnostic is installed under
`/opt/lumenos/diagnostics`; GI is available for a later explicit watched capture.

`web-component.json` binds source names, exact installed bytes, modes, units and
the source-tree digest. The final staged-root check re-reads these files. Image
artifact hashes include both web receipts; release packaging requires equality
with `build-components.json` and the corresponding source files. An older image
cannot silently acquire the new kiosk claim by copying a newer lock next to it.
The release also contains the exact web/helper/service sources.

## Services and configuration

* `lumenos-compositor.service` remains the sole Weston/seat/VT owner, resolves
  LCDIF by platform identity, and keeps its fresh GC600 readiness gate. It owns
  tty2 and returns to tty1 on stop. The portrait output remains LVDS-1,
  `transform=rotate-90`, mode=current, scale=1.
* `lumenos-web.service` serves only receipt-listed assets and three bounded JSON
  feeds on **127.0.0.1:8080**. No listing, CGI, upload or settings writer exists.
  Dynamic data is `/run/lumenos/ui/{state,conditions,brief}.json`; the existing
  tmpfiles rule recreates this mirror-owned subtree under root-owned
  `/run/lumenos`. Root presence/health paths remain outside the writable subtree.
* `lumenos-kiosk.service` is an unprivileged client of the managed compositor.
  Its bounded startup requires a current compositor health record, an actual
  Wayland registry roundtrip advertising `xdg_wm_base`, and the matching HTTP
  component digest. A socket file alone is insufficient. It uses a clean child
  environment and `setpriv --inh-caps=-all --ambient-caps=-all cog -P wl`.
  WPE's bwrap sandbox stays enabled; no broad camera permission is granted.
* `lumenos-ui-state`, `lumenos-conditions` and `lumenos-brief` run separately as
  mirror. No feeder is before/required by NetworkManager, SSH or firstboot.
  The native state bridge reads the shared dim policy without device writes.

Set optional location/model values in `/etc/lumenos/kiosk.conf` (systemd
EnvironmentFile syntax). Weather requires LAT/LON; tides require TIDE_STATION.
No location or house-model address is baked in. Without configuration, feeders
publish unavailable data and the clock remains usable. `LOCATION_CONF` remains
supported by the source weather worker. `BRIEF_OUT` and `BRIEF_CONDITIONS` allow
the model worker to use the runtime directory rather than write into code.

The initial timezone is America/New_York. Firstboot's selected timezone replaces
it; the launcher never exports a fixed TZ. No Wi-Fi/password/key/settings file or
real PARTUUID enters the generic image or receipts.

The generic kiosk URL includes `input=native`. It does not activate the browser
camera, fetch MediaPipe or claim that native gesture recognition exists. Camera
capture is blocked in this server's browser permission policy; native scalar
hooks remain the intended source. Existing preview URLs retain their opt-in
browser path. Native presence/dim and the other prototype sensors keep their
absent enable markers. The motion detector is still unqualified, so a generic
boot cannot silently start it or turn the backlight off.

## Qualification still required

Offline fixtures exercise file/hash/permission refusal, read-only HTTP routing,
missing configuration, clean environments and bounded protocol readiness. Those
checks do **not** establish a visible Cog frame, sandbox/seat behavior at cold
boot, browser renderer selection, service recovery, native camera detection or
two-build byte reproducibility. A full newly built image and a user-watched
first boot remain separate tests. Readiness removes the known socket-only
precondition; it does not claim the manual Cog startup race has been diagnosed.

Install policy remains `userdata #9 + personalized boot_b #4`; preserve accepted
working env on reflash. A separately reviewed pristine env transaction, when
needed, comes last. Keep boot_a/super/GPT/boot0/boot1 and all other regions intact.
See `lumenos-install.md`. None of the image integration arms a device or changes
lemonshatter's held Rust/SDP files.
