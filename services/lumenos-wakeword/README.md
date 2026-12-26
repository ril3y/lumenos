# lumenos-wakeword: "hey lumen" on the Mirror

Status: **built and tested off-device on zeus. Not installed, not enabled, not qualified on
hardware.** The models are a test build (handoff: `hey_lumen` 23.7% recall at 0.35 false
triggers per hour on synthetic clips). Use this to bring up the pipeline, not as a finished feature.

What it does: listens to the mic, runs openWakeWord (melspectrogram → embedding → `hey_lumen`,
16 kHz, 80 ms frames, CPU only), and on a trigger:
1. starts recording the request **at detection** (0.5 s pre-roll) and asks control to show the
   **voice modal** (`voice` op, below). Only after control confirms the modal is visible does it
   play the wake sound. If it is not confirmed, the request is dropped: no sound, nothing sent;
2. records until you stop talking (see "Request timing");
3. POSTs the WAV to the configured **voice bridge** on zeus (`bridge.url`) with
   `X-Lumen-Wait: 1`, while the modal shows "Hermes is thinking". The bridge replies when Hermes
   is done; the answer appears as a normal Hermes agent card (drawn by the bridge), and the modal
   closes, or shows "Didn't catch that" / "Hermes didn't answer". If the URL is unset, it logs
   the drop and shows "Voice bridge not configured".

Without control's adapter (development bypass only) there is no modal and no sound: toasts.

## Request timing

Riley's live test (2026-12-24) hit two faults: three of nine captures were exactly 1.44 s (the
capture ended before he spoke) and one was cut at the 8 s cap. Cause: speech "started" on the
tail of "hey lumen" and on the beep, then 0.8 s of quiet ended the request. Now:

| `request.` | default | cap | meaning |
|---|---|---|---|
| `start_timeout_s` | 6 | 10 | from detection; no speech in this window ends the request ("Didn't catch that") |
| `silence_ms` | 1300 | 3000 | quiet after speech has started that ends the request (natural pauses are shorter) |
| `max_s` | 15 | 20 | whole WAV, pre-roll included (the bridge accepts up to 20.5 s) |
| `preroll_ms` | 500 | 1500 | audio before detection kept at the front |
| `start_guard_ms` | 400 | 1000 | after detection, speech cannot *start* (the wake-word tail) |
| `sound_guard_ms` | 700 | 2000 | from when the wake sound is played, speech cannot *start* |

The guards never drop audio; they only keep the wake-word tail and the beep from counting as
"the request has begun". `tests/test_wakeword_voice.py` replays Riley's own recordings (five
takes joined with 0.9–1.2 s pauses, about 8 s) after a wake word and the beep, at fast and slow
ACK and reply timings, and checks the posted WAV holds all of it. It also checks that the old
timing reproduces the 1.44 s failure.

## Voice modal (indicator `voice` op)

`wake` → `listening` (input `level` 0..1, at most 10 updates/s) → `thinking` → `answered` |
`error` (with a short text) | `idle`, all with the same 16-hex `request_id` the bridge gets. Each
state carries `ttl_s` (≤ 90) as a dead-man; the daemon re-sends the current state before a
third of it has passed. The traffic runs on its own thread, so a slow adapter never stalls the
capture. A `listening` update refused as not visible also stops the capture (not sent). A wake
word heard while a request is still being answered is ignored. States of a superseded request
are never sent. Config: `voice.enabled`, `voice.sound`, `voice.sound_device` (`speakers`).

The wake sound is not generated: it is the approved freedesktop "complete" sound
(sound-theme-freedesktop 0.8, CC-BY-3.0, Dr. Richard Boulanger et al) that the image installs
as `/usr/share/lumenos/media/chime.wav` with `CREDITS.txt` and `CC-BY-3.0.txt` beside it (source:
`services/lumenos-media/assets/`). It is validated once at start (root-owned regular file,
≤ 512 KiB, 16-bit PCM WAV, ≤ 2 s; otherwise no sound) and piped to a bounded `aplay` (duration
+ 1 s, then SIGTERM, SIGKILL after 0.5 s). The modal stays confirmed while it plays (re-checked
every 0.25 s); losing it, any other state, a newer wake, lease loss, stop or disable stops the
sound first. Speech cannot start until the sound has ended (`sound_guard_ms` is raised to the
sound's length + 100 ms).

Display asleep: control grants the protected glyph only while the panel is known lit, so the
daemon holds no lease and has no microphone open while it is dark; it re-arms every 3 s and
resumes when the display wakes. Protocol: `INDICATOR-PROTOCOL.md`.

## Files

| Path on the Mirror | From |
|---|---|
| `/opt/lumenos/wakeword/lumenos-wakeword` (+ `lumenos_wakeword/`) | the daemon |
| `/opt/lumenos/wakeword/lumenos-wakeword-data` | data collection helper (list/label/record/background/purge) |
| `/opt/lumenos/wakeword/lumenos-wakeword-bench` | CPU/latency bench |
| `/opt/lumenos/wakeword/models/` | `models.lock.json` + the 3 model files per runtime, hash-checked at staging **and** at every start |
| `/etc/systemd/system/lumenos-wakeword.service` | the unit (off by default) |
| `/usr/lib/sysusers.d/lumenos-wakeword.conf` | system user `lumenos-wakeword`, member of `audio` only |
| `/usr/share/lumenos/wakeword/wakeword.example.json` | example config; the real `/etc/lumenos/wakeword.json` is **not** shipped |
| `/var/lib/lumenos-wakeword/spool/` | only in collect mode (0700, files 0600) |

`image/prepare-wakeword.py --root <stage> --receipt <file>` stages all of this. Models are
not in git: it copies them from `--models-source` and aborts on any missing file or size/sha256
mismatch against `models.lock.json` (before the first write; nothing is left half-staged).

## Models in the image (build input)

`image/build-image.sh` ships this component **installed but disabled** in every image, models
included. The models are a required, hash-locked build input, like the GC520 SDK and the
control helper dist:

- Pass `--wakeword-models DIR` (or `LUMENOS_WAKEWORD_MODELS=DIR`) to `scripts/build-system.sh`,
  `scripts/build-in-container.sh` or `image/build-image.sh`. `DIR` is laid out like the training
  tree: the `source` paths in `models.lock.json` are relative to it (on zeus that is
  `/fast-pool/projects/lumenos-wakeword`). The container build bind-mounts it read-only at
  `/inputs/wakeword-models`: the container has no zeus path and there is no default.
- Every model is verified against `models.lock.json` **before debootstrap** (`prepare-wakeword.py
  --verify-models`) and again while staging. A missing, unset or mismatched directory **fails
  the build loudly** (exit 2). There is no "stage without models" mode: same lock + same bytes =
  same image, so release builds stay reproducible, and an image can never carry a wake-word
  component that cannot start.
- The image stages the `onnx` runtime only (Debian `python3-onnxruntime`, from
  `image/required-wakeword-packages.txt`, now part of the package plan; manifest
  `image-wakeword-packages.json`). LiteRT models are not shipped.
- Receipt: `dist/wakeword-component.json` (`state: installed-off`, `models_present: true`,
  `models_lock_sha256`, `listening_requires_indicator: true`, `microphone_default: deny`,
  `unit_enabled: false`, every file with bytes/sha256/mode). It is in `SHA256SUMS.files` and the
  artifact manifest.

What "disabled" means in the image, checked by `check-image-profile.py root --wakeword-component`
(`prepare-wakeword.validate`): every file present, root-owned, with the recorded mode and bytes,
under non-writable directories; the unit keeps both `ConditionPathExists` gates and has no
`*.wants`/`*.requires` link; no `/etc/lumenos/wakeword.json`, no
`/etc/lumenos/sensors/enable-wakeword`, no `/etc/lumenos/privacy/microphone-allowed` (the
microphone master defaults to deny); control's privacy drop-in for this unit is present. The
build runs `systemd-sysusers` for `lumenos-wakeword` and never enables the unit.

Enabling fails closed until control's protected indicator adapter exists: with
`required_for_listening` true (the code default and the example), the daemon exits 3 before
the microphone is opened when no adapter answers (`tests/test_wakeword_image.py`).

## Inference runtime: onnxruntime 1.23.2 (locked PyPI wheel), not the Debian package

| Option | On the Cortex-A53 | Notes |
|---|---|---|
| **PyPI `onnxruntime` 1.23.2 wheel + Debian `python3-numpy`** | **works** | **Chosen.** Pinned by sha256 in `build/locks/wakeword-runtime.json`, together with every file it unpacks to. `image/prepare-wakeword.py` unpacks it whole into `/opt/lumenos/wakeword/vendor`, and the launchers put that directory ahead of dist-packages. No pip, nothing executed at build time. It is the same version the zeus tests and the training venv run. |
| Debian trixie `python3-onnxruntime` 1.21.0+dfsg-1 | **SIGILL at import** | A static initializer in `softmax_kernel_neon_fp16.cpp` executes `fmov v25.4h` (FEAT_FP16, ARMv8.2) before ORT's CPU dispatch, so every ARMv8.0 core (A53, A72) dies on `import onnxruntime`. Upstream microsoft/onnxruntime#23957 (cause #23597, fix #23978, released in 1.21.1). Debian has not backported it. `libonnxruntime.so.1.21` has the same constructor. Removed from the image. |
| `ai-edge-litert` 2.5.0 | works | Also verified (same scores), but it needs the `.tflite` models, which the image does not ship. |
| `tflite-runtime` 2.14 | n/a | Its last wheels stop at Python 3.11. |

`image/build-image.sh` fetches and hash-checks the wheel before any image work, into a cache
outside the destructive work directory (`--wakeword-runtime DIR`, `LUMENOS_WAKEWORD_RUNTIME`,
default `/var/cache/lumenos/wakeword-runtime`), and staging re-checks it byte for byte.
Image validation binds the whole `/opt/lumenos/wakeword` tree to the locked file set: an
extra module, bytecode, symlink or directory there is refused, because the launcher's own
directory and `vendor/` come first on `sys.path`.

Qualification so far: under qemu-user `-cpu cortex-a53` (the Mirror's exact feature list
minus `evtstrm`) on the 502aa21 rootfs, `lumenos-wakeword --check` from `vendor/` returns
ok, and real held-out clips score identically to x86 ORT 1.23.2 (6 decimals). PyPI 1.21.0
reproduces the SIGILL; 1.21.1, 1.22.0, 1.31.1 and 1.32.0 also pass. Still to do on the
Mirror: `--check` and `lumenos-wakeword-bench` under the unit's sandbox (MemoryMax,
SystemCallFilter, CPUQuota), and real-chip latency.

LiteRT (`"runtime": "tflite"`) stays a separate option that must be selected explicitly and
qualified on its own (hash-pinned, ABI-checked image component; never an ad-hoc pip install
on the device). The code never switches runtime or threshold by itself: a missing runtime is
an error at start. On zeus, ONNX and LiteRT give identical scores on the validation clips.

`webrtcvad` is not in Debian either. The default `"vad": "auto"` uses it if present and
otherwise falls back to the built-in energy VAD, which needs nothing extra. The noise floor
comes from the 2 s of audio before the trigger.

New image packages needed: `image/required-wakeword-packages.txt` lists `python3-numpy` and
`python3-onnxruntime`. `prepare-wakeword.py` records in its receipt whether a staged root's dpkg
status has them. Wiring them into the locked `image/packages.txt` and the image build belongs
to the image owner.

## Audio capture

The default is `arecord -D mic -f S32_LE -r 48000 -c 2`. `mic` is the PCM defined in
`/etc/asound.conf` (softvol +gain → dsnoop → `hw:0,1`, the SAI5 I2S mics). The service keeps
channel 0 (D5 notes) and decimates 48k→16k in-process with a windowed-sinc low-pass, because
ALSA plug's linear resampler aliases. dsnoop lets other readers share the mic.
`"backend": "pipewire"` uses `pw-record --target <node>` instead, for example
`alsa_input.platform-sound-tas5806.capture.1.0`. That only works if the service can reach a
PipeWire socket, which the system user cannot do today. **Verify on hardware** whether
PipeWire/WirePlumber holds `hw:0,1` open, which would make dsnoop fail with EBUSY.

## Toasts and the protected indicator

These are two different things:
- **Protected microphone indicator: a lease.** It comes from control's UID-scoped local
  adapter (protocol: `INDICATOR-PROTOCOL.md`; control side to be built by code-lulu). Collection
  mode and the `record`/`background` tools **fail closed**. They refuse to start, and never open
  the mic, unless a `mic-recording` lease is held. When it lapses they **stop capture**: the
  capture child is terminated and reaped (bounded polling reads plus the lease's own on-lost
  callback, so a silent-but-alive child cannot hold the mic). Normal listening also needs a
  `mic-listening` lease: `indicator.required_for_listening` defaults to **true**, so without the
  adapter the service refuses to listen (exit 3). `false` is a development-only attended bypass;
  never ship it. The adapter isn't built yet, so **today the wake word, collection and sample
  recording all refuse to run**: the component ships disabled behind the microphone master.
- **Ordinary feedback toasts** ("Listening…", "Thinking…", bridge errors), used only when there
  is no voice modal. These are best effort and never block audio:
  - `notify.backend: "local"` uses the adapter's `toast` op.
  - `"log"` (the default) writes to the journal only.
  - `"https-transitional"` uses `POST /v1/notify` with a dedicated `cards:write` key (systemd
    credential `lumenos-wakeword.control-key`, TLS checked against the control cert). It is for
    attended bring-up only. **`notify.url` is not checked to be this Mirror; config can point it
    anywhere, so this is not a guaranteed-local path.** The generated IP allow-list doesn't prove
    an address is this Mirror either. A toast is never the microphone indicator: it can be
    evicted (three-toast lane), expire, or go unseen while the screen sleeps.

## Network policy

The unit has `IPAddressDeny=any` and `IPAddressAllow=localhost`. `IPAddressAllow` takes IP
literals only, so the install generates a drop-in from the config:

```
/usr/bin/python3 -I /opt/lumenos/wakeword/lumenos-wakeword --print-network-dropin \
  > /etc/systemd/system/lumenos-wakeword.service.d/50-network.conf
```

It allows exactly the bridge host and the control origin. Regenerate it when either address
changes. The bridge URL must be `https://`, or `http://` to a LAN IP literal with
`"allow_plaintext": true` (for the zeus stub). Public plaintext is refused. Nothing here listens.

## Install (LATER, only with Riley's explicit OK)

Installing, enabling and recording on the Mirror all need Riley's fresh OK. These steps are
written down ahead of time. Do not run them without that OK.

1. On zeus: `python3 image/prepare-wakeword.py --root /tmp/ww-stage --receipt /tmp/ww-receipt.json --runtime onnx`
   and check the receipt.
2. Make sure `python3-numpy` and `python3-onnxruntime` are on the Mirror, from the image or
   with `apt install` from the pinned snapshot (OK needed).
3. Copy the stage to the Mirror: `tar -C /tmp/ww-stage -cf - . | ssh root@<mirror> 'tar --no-overwrite-dir -C / -xf -'`.
   Then `systemd-sysusers` and `systemctl daemon-reload`.
4. Config: `cp /usr/share/lumenos/wakeword/wakeword.example.json /etc/lumenos/wakeword.json`
   and edit it: set `bridge.url`. Set `notify` to `{"backend":"local"}` once the adapter exists,
   or for attended bring-up only to `{"backend":"https-transitional","url":"https://<mirror-ip>:8443"}`.
   Then run `chmod 0644 /etc/lumenos/wakeword.json`.
5. Secrets (only if used): `install -d -m 0700 /etc/credstore`, then `install -m 0600 /dev/stdin /etc/credstore/lumenos-wakeword.bridge-token`.
   Add `lumenos-wakeword.control-key` (a cards:write key) only for the https-transitional toasts.
6. Network drop-in (above). Then run `sudo -u lumenos-wakeword /usr/bin/python3 -I /opt/lumenos/wakeword/lumenos-wakeword --check`
   and confirm it prints `"ok": true` with the model hashes verified.
7. **Run the CPU check (below) before enabling.**
8. Turn it on from the owner site → Services → Wake word. Microphone services need the
   password again, and the Camera & microphone master must allow the microphone. The registry
   helper creates `/etc/lumenos/sensors/enable-wakeword`.
9. Rollback: `systemctl disable --now lumenos-wakeword`, remove the marker and `/etc/lumenos/wakeword.json`.
   Optionally remove `/opt/lumenos/wakeword`, the unit, the drop-in and the credentials.

Services registry integration: control owns and stages the registry entry
`/usr/share/lumenos/services/wakeword.json` (`services/lumenos-control/server/services/wakeword.json`),
so Wake word is listed even when this component is absent; this component does not write or claim
that path. Control maps `wakeword` -> `lumenos-wakeword.service`, `wakeword-marker` ->
`/etc/lumenos/sensors/enable-wakeword`, `[microphone, network]`, and refuses Start/Manual/Automatic
while `/etc/lumenos/wakeword.json` is missing or untrusted (Stop/Off still work). The microphone
privacy master (`/etc/lumenos/privacy/microphone-allowed`, control's privacy drop-in for this unit)
must be Allowed as well. The unit's `--check` preflight remains the semantic validator.

## CPU check (on the Mirror, before enabling)

On-glass 60 fps video is sensitive to CPU co-tenants. An ffmpeg probe once caused 4 missed
vblanks. Measure the following, all read-only:

1. Idle baseline: `nice -n 10 /opt/lumenos/wakeword/lumenos-wakeword-bench --models-dir /opt/lumenos/wakeword/models --seconds 120 --label idle`.
2. Live mic path: the same with `--live` (needs the config for the capture settings). This adds
   arecord and the decimation.
3. Under video: start the usual 60 fps video test (the GC520 player cadence run that reports
   presented frames and missed vblanks). Run step 2 with `--label video` at the same time.
   Then repeat the video run **without** the bench.
4. Pass criteria (proposed): the video run shows **the same missed-vblank count with and without
   the bench** (0 more). Bench `inference_ms.p99` stays under 40 ms. `frames_over_80ms` is 0.
   `process_cpu_pct_of_one_core` is ≤ 15%. On zeus x86 it measures p50 2.5 ms and about 3.4%
   of a core; the A53 will be several times slower.
5. If it fails: try `--runtime tflite` (LiteRT), set `AllowedCPUs=3` in the unit, or lower `CPUQuota`.

## Data collection (OFF by default)

The handoff asks for real "hey lumen" clips, background room audio and false-trigger clips.
All of the following need control's indicator adapter (above) and refuse without it.
- **Trigger clips:** set `"collect": {"enabled": true}` and restart. The service starts only
  if it gets a `mic-recording` lease; it never creates the spool before that. Each trigger
  saves 2 s (1.5 s before, 0.5 s after) to `spool/unreviewed/`, and only while the lease is
  valid. Review them by ear and run
  `lumenos-wakeword-data label <clip> positive|false_triggers|delete`.
- **Positive samples:** `lumenos-wakeword-data record --count 30 --speaker <name>`. It checks
  the arguments, then root, then the lease, all before opening the mic. Prompts ("Say "hey
  lumen" now (n/30)") go through the adapter's toast op. Vary the distance and the tone.
- **Background:** `lumenos-wakeword-data background --minutes 30 --i-have-household-consent`.
  This records 10 s chunks. Without the flag it refuses **before anything opens the mic**,
  because room audio can contain speech. Flag any clip that has people talking.
- **Spool safety:** the spool sits in the service-writable StateDirectory, and root tools act
  on it. Every operation walks it with held directory descriptors and `O_NOFOLLOW`. A
  symlinked spool, category or clip, a FIFO or any other special file is refused before
  anything is written, renamed, chowned or deleted, and `purge` deletes nothing if a category
  holds a non-clip entry.
- **To zeus:** run `tools/wakeword-pull-samples.py --host root@<mirror> --label <mirror-name>`
  on zeus, by hand. It copies only the reviewed `positive/`, `background/` and
  `false_triggers/` folders into `/fast-pool/projects/lumenos-wakeword/data/real/…`, checks each
  WAV (16 kHz mono s16, 30 s or less), never overwrites, and deletes from the Mirror only with
  `--purge`. Nothing is uploaded automatically.

## Privacy

- The mic is open only while the service runs. It is off by default, and turning it on needs
  the owner password.
- **Normal mode makes no intentional audio-file writes.** Frames stay in memory: a 2 s ring
  plus the current request. A test blocks every file write during a full trigger → record →
  POST cycle. The request WAV is zeroed after the POST, whether it succeeded or not, and a
  queued request older than 5 s is dropped, never sent late. Zeroing is best effort: copies
  made by Python, the socket layer or the OS (swap, page cache) are not guaranteed erased.
  `LimitCORE=0` keeps buffers out of core dumps. The unit can write only its state directory,
  and normal mode doesn't use it.
- Audio leaves the Mirror only as the request POST to the configured bridge, which is your
  zeus. It is never sent anywhere else and never sent before a trigger.
- Logs hold scores, durations and request ids only. They never hold audio or transcripts.
- Collect mode stores clips on the Mirror (root/service-only, 0600) only while a protected
  `mic-recording` indicator lease is held. Copying them off is a manual step.
- Bridge POSTs have one total deadline across DNS, connect, TLS, send, response head and body,
  so a slow peer cannot stretch them. There are no retries.

## Tests (zeus)

```
python3 -I -m unittest discover -s tests -p 'test_wakeword_service.py'     # numpy only
python3 -I -m unittest discover -s tests -p 'test_wakeword_voice.py'       # timing, voice modal, bridge wait mode
python3 -I -m unittest discover -s tests -p 'test_wakeword_packaging.py'   # stdlib
python3 -I -m unittest discover -s tests -p 'test_wakeword_review.py'      # review regressions
python3 -I -m unittest discover -s tests -p 'test_wakeword_lease_races.py' # lease expiry/callback races
python3 -I -m unittest discover -s tests -p 'test_wakeword_image.py'       # image wiring, ships off
/fast-pool/projects/lumenos-wakeword/venv/bin/python -I -m unittest discover -s tests -p 'test_wakeword_engine.py'
```

The engine tests need onnxruntime and/or ai-edge-litert plus the training tree. They are skipped
when those are missing. The bridge stub for manual end-to-end runs is
`python3 tools/voice-bridge-stub.py --bind <zeus-ip> --port 8790`. It logs metadata only.

## Must be verified on hardware

1. The CPU and missed-vblank check under video (above).
2. Real detection rate and false triggers per hour through the Mirror's own mic and distance.
   Tune `threshold` (start at 0.5).
3. That arecord on `mic` (dsnoop) coexists with PipeWire/WirePlumber.
4. The mic gain (softvol "Mic Capture Volume") gives speech levels the model likes. Check the
   bench `peak_score` while saying the phrase.
5. Self-triggering from the Mirror's own speakers. There is no echo cancellation yet.
6. `MemoryDenyWriteExecute=yes` with the exact arm64 Debian onnxruntime. It is a qualification
   item, with no claim either way until then. Enable it if it works, otherwise document a narrow
   exception.
7. The locked models replayed in the exact Debian package closure (onnxruntime 1.21, NumPy 2),
   plus RSS under `MemoryMax=192M`.
8. Once control's adapter exists: lease, renew and loss behaviour, and the screen-off decision
   (`INDICATOR-PROTOCOL.md`).
