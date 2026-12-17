# On-mirror UI release integration

The LumenOS face is the **web UI** from its own repo,
[github.com/ril3y/lumenos-ui](https://github.com/ril3y/lumenos-ui). The earlier
Qt Quick prototype in that repo was never released and is retired (branch
`qt-prototype`). The image consumes a pinned, signed release, never a sibling
source checkout or a floating branch.

- `build/locks/lumenos-ui.json` (schema 2) pins one release: tag, source commit,
  `platform_api`, and the manifest and archive by HTTPS URL, size and sha256.
- `image/prepare-ui-release.py` verifies them with the **on-device updater's
  own code** (`services/lumenos-update/lumenos-update`). It checks every file
  against the manifest and accepts only regular files under `www/` and `lib/`.
  It installs the release at `/opt/lumenos/ui/<version>`, with an atomic
  `current` link. An offline build can supply the two files with
  `LUMENOS_UI_CACHE=<dir>`.
- `lumenos-web` serves `/ui/lumenos-ui/` from `current/www`, checking each
  asset against that release's manifest. The feeder units run
  `current/lib/*.py`. `/healthz` reports `ui_version`.
- `image/check-image-profile.py` re-validates the installed release file by
  file (`ui-component.json`).
- After install, `lumenos-update.timer` keeps the UI current from signed
  GitHub releases, with health-checked automatic rollback. See
  [lumenos-updates.md](lumenos-updates.md).

To change the UI shipped in the image: tag a release in lumenos-ui, then update
the lock (URLs, sizes and sha256 from the release assets, plus the commit).

## Legacy Qt runtime (still installed, not used)

The Qt packages below are still installed by `required-ui-packages.txt`; they
can be dropped in a later image to save roughly 55–75 MiB. Nothing launches the
Qt client.


`image/required-ui-packages.txt` is enforced alongside the GPU manifest, with
exact missing package names and an installed ARM64 inventory. It contains
Core/Gui/Qml/Quick/OpenGL libraries, QPA/Wayland and SVG plugins, QtQml models/
workerscript, QtQuick/Window/Shapes QML modules, QtMultimedia library/QML module
and fonts-manrope. Development SDKs, Qt Quick3D, WebEngine, a new compositor and
bundled Qt/Mesa are not required. ELF checks cover the runtime libraries and
Wayland-EGL, Shapes, SVG and media plugins; no target Qt app runs in chroot.

The locked trixie snapshot provides Qt 6.8.2 for ARM64. A dependency-closure
estimate over the reference package set adds about **57 MiB installed** and
**13 MiB of .deb downloads**, including Manrope. This is not an apt-solved delta
against an actual final rootfs, nor a measured compressed-image increase. Budget
roughly 55–75 MiB plus the future UI/assets; verify actual fit during image build.
Package inventory records exact Debian revisions, and the UI ABI contract is
explicitly 6.8.2; incompatible Qt versions refuse profile validation.

The snapshot's `qt6-wayland` provides `libqwayland-egl.so`; `qt6-svg-plugins`
provides the SVG image loader; QtQuick.Shapes provides `libqmlshapesplugin.so`.
The actual trixie `libqt6multimedia6` package contains **the FFmpeg media plugin**
and no GStreamer media plugin. Installing QtMultimedia is runtime preparation,
not a QtMultimedia→GStreamer→Hantro/NV12 or zero-copy implementation. A later
video integration must explicitly supply/qualify the chosen backend or use the
separately qualified player; forcing an unavailable backend by environment is
not a solution. See [Debian media plugin files](https://packages.debian.org/trixie/arm64/libqt6multimedia6/filelist),
[Qt Multimedia backend guidance](https://doc.qt.io/qt-6.8/qtmultimedia-index.html)
and [SVG plugin file list](https://packages.debian.org/trixie/arm64/qt6-svg-plugins/filelist).
The size/index evidence was checked against the image's pinned InRelease.

## Artifact and pin contract

The initial supported format is **tar.gz**, containing data files only. This
keeps service ownership, dependency resolution and privilege policy in the image;
it avoids running UI-supplied .deb maintainer scripts. A future .deb adapter
would need a separately reviewed packaging contract.

Set lock `status=pinned` with `release={tag, source_commit, url, bytes, sha256,
format:"tar.gz"}` and the existing `runtime_abi`. Tag is an explicit v-semver,
commit is full 40-hex, SHA256 is 64-hex, URL is stable credential/query-free HTTPS.
Do not invent these fields for the scaffold or use `latest`. `--archive` allows
an offline local copy, still checked against the same external pin.

Archive root layout (no enclosing directory):

```
manifest.json
bin/lumenos-ui
share/licenses/lumenos-ui/LICENSE
share/...                    # optional application assets/font notices
```

`manifest.json` has schema 1, project `lumenos-ui`, version equal to tag without
the leading v, matching source_commit and runtime_abi, fixed entrypoint
`bin/lumenos-ui`, and `files` keyed by every payload path. Each record contains
SHA256, exact byte length and numeric mode (493 for the executable,420 for data).
The manifest itself is 0644 and is not self-listed. Runtime ABI is
`{distribution:"debian-trixie",architecture:"arm64",qt:"6.8.2",
display:"wayland",graphics:"opengl-es2"}`. These compatibility declarations
must come from the UI release build; ELF checks prove architecture, not runtime
API/graphics behavior. Bundle native ARM64 ELF and resources; do not bundle a
different Qt/Mesa under lib/ or an image/system unit.

The preparer checks the external archive pin before parsing; bounds compressed/
expanded bytes and member count; refuses links/devices, traversal, duplicate/
undeclared files, wrong ABI/ELF, lengths, modes and digests. It writes only a fresh
staging directory beneath image `/opt` and renames one complete generation to
`/opt/lumenos-ui`; it never overwrites an existing app. `release.json` is reserved
for the image-generated receipt. This is an image assembler, not a live updater
or independently signed release-authentication service.

`ui-component.json` records lock digest, release identity, exact installed-file
records, ABI and `hardware_qualified=false`. `image-ui-packages.json` records
installed runtime versions. Both feed `build-components.json.ui`, final artifact
hashes and the generic bundle. Installed receipt/payload agreement is checked
before image publication; runtime launch rechecks root ownership/modes/digests.

## Wayland launch contract

The image-owned `lumenos-ui.service` runs as **mirror**, requires/binds to
`lumenos-compositor.service`, and starts after its Type=notify gate. It creates
no new PAM seat or VT. The launcher obtains fresh `mirror-compositor --health`
evidence, checks the same UID, derives `/run/user/<actualUID>` dynamically and
connects to **wayland-lumenos**. It does not assume UID1000 or wayland-0.

The client forces Wayland/Wayland-EGL and the OpenGL RHI and strips inherited
software-backend/library overrides. These are settings, not proof the Qt client
rendered on GC600. The client process is Type=simple with no restart loop: process
active is not first-frame/renderer readiness. Its failure does not require
networking/SSH/firstboot to stop, or take the compositor's seat/VT. Cache files
use the mirror-owned service cache directory. Weston owns rotate-90; the UI
submits unrotated fullscreen surfaces.

## Needed from the UI repo before release

- Reachable immutable artifact URL/tag/hash/byte count, full source commit and
  source repository/build provenance; exact schema manifest and app license.
- ARM64 build against this Debian/Qt6.8.2 runtime (including QML AOT compatibility),
  successful QML/resource smoke checks, and explicit OpenGLES2 surface request
  before QGuiApplication construction. Qualify CurveRenderer shaders on GC600.
- Instrument Sans assets/licensing and font registration or an explicit fallback;
  Manrope is available from Debian, but naming a font in QML does not supply it.
- UI-side current-process renderer/first-frame evidence and actual panel tests.
  Reconcile the scaffold's draft weston.service/wayland-0/root client unit with
  this image contract; the release tar must not overwrite the image-owned unit.
- A separately demonstrated media backend/import path before claiming ambient
  hardware video or zero-copy; static weather/gesture scaffolds are not bindings.

No UI source was vendored, no release was invented/downloaded, no Qt app was
executed and no hardware/held installer-engine changes occur in this plumbing.
