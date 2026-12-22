# lumenos-wakeword: "hey lumen" on the Mirror

Status: **built and tested off-device on zeus. Not installed, not enabled, not qualified on
hardware.** The models are a test build (handoff: `hey_lumen` 23.7% recall at 0.35 false
triggers per hour on synthetic clips). Use this to bring up the pipeline, not as a finished feature.

What it does: listens to the mic, runs openWakeWord (melspectrogram → embedding → `hey_lumen`,
16 kHz, 80 ms frames, CPU only), and on a trigger:
1. shows a **"Listening…"** toast (Display API `notify`, `ttl_s` 5);
2. records the request until you stop talking (VAD; 8 s hard cap; 0.5 s pre-roll);
3. POSTs the WAV to the configured **voice bridge** on zeus (`bridge.url`). If the URL is
   unset, it logs the drop and toasts "Voice bridge not configured". The answer comes back as
   a Hermes card through the existing `mirror` MCP tools; this service never shows answers.

## Files

| Path on the Mirror | From |
|---|---|
| `/opt/lumenos/wakeword/lumenos-wakeword` (+ `lumenos_wakeword/`) | the daemon |
| `/opt/lumenos/wakeword/lumenos-wakeword-data` | data collection helper (list/label/record/background/purge) |
| `/opt/lumenos/wakeword/lumenos-wakeword-bench` | CPU/latency bench |
| `/opt/lumenos/wakeword/models/` | `models.lock.json` + the 3 model files per runtime, hash-checked at staging **and** at every start |
| `/etc/systemd/system/lumenos-wakeword.service` | the unit (off by default) |
| `/usr/lib/sysusers.d/lumenos-wakeword.conf` | system user `lumenos-wakeword`, member of `audio` only |
| `/usr/share/lumenos/services/wakeword.json` | Services registry entry (`uses: microphone, network`, default off) |
| `/usr/share/lumenos/wakeword/wakeword.example.json` | example config; the real `/etc/lumenos/wakeword.json` is **not** shipped |
| `/var/lib/lumenos-wakeword/spool/` | only in collect mode (0700, files 0600) |

`image/prepare-wakeword.py --root <stage> --receipt <file>` stages all of this. Models are
not in git: it copies them from the zeus training tree and aborts on any size/sha256 mismatch
against `models.lock.json`.

## Inference runtime: onnxruntime (Debian package), LiteRT as the fallback

| Option | Debian trixie arm64 | Notes |
|---|---|---|
| **`python3-onnxruntime` 1.21 + `python3-numpy`** | **yes** (main, arm64) | **Chosen.** Signed apt packages from the same pinned snapshot as the rest of the image, so it fits the reproducible image build. Uses the `.onnx` models. |
| `ai-edge-litert` (LiteRT, the TFLite runtime's successor) | no | PyPI has aarch64 manylinux wheels for Python 3.13. It uses the `.tflite` models the handoff suggests for ARM. Would need a hash-pinned wheel lock (`pip --require-hashes`) in a venv. |
| `tflite-runtime` 2.14 | no | Its last wheels stop at Python 3.11. Trixie ships 3.13, so it isn't an option. |
| `openwakeword` package | no | Not needed. `engine.py` reimplements its streaming feature pipeline. Tests show the scores match openwakeword 0.6.0 to within 1e-4 (they are actually identical) for both runtimes. |

`"runtime": "tflite"` switches to LiteRT without code changes, if `ai_edge_litert` or
`tflite_runtime` is importable. Pick it if the CPU check shows onnxruntime is too heavy
on the A53. On zeus, ONNX and LiteRT give identical scores on the validation clips.

`webrtcvad` is not in Debian either. The default `"vad": "auto"` uses it if present and
otherwise falls back to the built-in energy VAD, which needs nothing extra. The noise floor
comes from the 2 s of audio before the trigger.

New image packages needed (not added to `image/packages.txt` yet; that list is locked and
belongs to the image owner): `python3-numpy`, `python3-onnxruntime`.

## Audio capture

The default is `arecord -D mic -f S32_LE -r 48000 -c 2`. `mic` is the PCM defined in
`/etc/asound.conf` (softvol +gain → dsnoop → `hw:0,1`, the SAI5 I2S mics). The service keeps
channel 0 (D5 notes) and decimates 48k→16k in-process with a windowed-sinc low-pass, because
ALSA plug's linear resampler aliases. dsnoop lets other readers share the mic.
`"backend": "pipewire"` uses `pw-record --target <node>` instead, for example
`alsa_input.platform-sound-tas5806.capture.1.0`. That only works if the service can reach a
PipeWire socket, which the system user cannot do today. **Verify on hardware** whether
PipeWire/WirePlumber holds `hw:0,1` open, which would make dsnoop fail with EBUSY.

## Toasts: the local, authorized path

The control server's only Unix socket (`kiosk.sock`) accepts only the `mirror` UID and has no
notify route. The service therefore uses the Display API it already has. Set
`notify.backend` to `"control"`, set `notify.url` to the Mirror's own control origin
(`https://<mirror-ip>:8443`), and give it a dedicated **`cards:write`** key (created on the
owner site, named e.g. "wake word"). Traffic to the Mirror's own address goes over loopback
in the kernel and never leaves the device. No new listener or endpoint is added. TLS is
verified against `/var/lib/lumenos-control-tls/cert.pem`. The key is a systemd credential,
never in the config. Toasts use one id per purpose (`wakeword-status`, `wakeword-collect`)
with `replace: true`, a fresh `Idempotency-Key` each time, and no more than one identical
toast per 2 s.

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
   and edit it: set `bridge.url`, and set `notify` to `{"backend":"control","url":"https://<mirror-ip>:8443"}`.
   Then run `chmod 0644 /etc/lumenos/wakeword.json`.
5. Secrets: `install -d -m 0700 /etc/credstore`, then `install -m 0600 /dev/stdin /etc/credstore/lumenos-wakeword.control-key`
   (paste the cards:write key). Add `lumenos-wakeword.bridge-token` the same way if the bridge wants one.
6. Network drop-in (above). Then run `sudo -u lumenos-wakeword /usr/bin/python3 -I /opt/lumenos/wakeword/lumenos-wakeword --check`
   and confirm it prints `"ok": true` with the model hashes verified.
7. **Run the CPU check (below) before enabling.**
8. Turn it on from the owner site → Services → Wake word. Microphone services need the
   password again. The registry helper creates `/etc/lumenos/sensors/enable-wakeword`. Until the
   helper knows this entry, turn it on by hand: `touch /etc/lumenos/sensors/enable-wakeword && systemctl start lumenos-wakeword`.
9. Rollback: `systemctl disable --now lumenos-wakeword`, remove the marker and `/etc/lumenos/wakeword.json`.
   Optionally remove `/opt/lumenos/wakeword`, the unit, the drop-in and the credentials.

Services registry integration: `services/lumenos-control/server/service_policy.py` (on the
control branch) has fixed `BUILTINS`/`MARKERS` tables. This entry needs
`'wakeword-marker': 'enable-wakeword'` in `MARKERS` and
`'wakeword': ('lumenos-wakeword.service', 'wakeword-marker', ['microphone', 'network'])` in `BUILTINS`.
It is a two-line change for the control owner. This branch doesn't touch control.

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
- **Trigger clips:** set `"collect": {"enabled": true}` and restart. While it is on, the glass
  shows a warning toast ("Wake-word data collection is ON …"), refreshed every 50 min and
  cleared when the service stops. Each trigger saves 2 s (1.5 s before, 0.5 s after) to
  `spool/unreviewed/`. Review them by ear and run
  `lumenos-wakeword-data label <clip> positive|false_triggers|delete`.
- **Positive samples:** `lumenos-wakeword-data record --count 30 --speaker <name>`. It prompts
  on the glass with "Say "hey lumen" now (n/30)" if you pass `--control-key-file`. Vary the
  distance and the tone.
- **Background:** `lumenos-wakeword-data background --minutes 30 --i-have-household-consent`.
  This records 10 s chunks. It refuses to run without the flag, because room audio can contain
  speech. Flag any clip that has people talking.
- **To zeus:** run `tools/wakeword-pull-samples.py --host root@<mirror> --label <mirror-name>`
  on zeus, by hand. It copies only the reviewed `positive/`, `background/` and
  `false_triggers/` folders into `/fast-pool/projects/lumenos-wakeword/data/real/…`, checks each
  WAV (16 kHz mono s16, 30 s or less), never overwrites, and deletes from the Mirror only with
  `--purge`. Nothing is uploaded automatically.

## Privacy

- The mic is open only while the service runs. It is off by default, and turning it on needs
  the owner password.
- **Normal mode writes no audio to disk.** Frames stay in memory: a 2 s ring plus the current
  request. The request WAV is zeroed after the POST, whether it succeeded or not. The unit can
  write only its state directory, and normal mode doesn't use it. A test blocks every file
  write during a full trigger → record → POST cycle.
- Audio leaves the Mirror only as the request POST to the configured bridge, which is your
  zeus. It is never sent anywhere else and never sent before a trigger.
- Logs hold scores, durations and request ids only. They never hold audio or transcripts.
- Collect mode stores clips on the Mirror (root/service-only, 0600) while a visible on-glass
  warning is up. Copying them off is a manual step.

## Tests (zeus)

```
python3 -I -m unittest discover -s tests -p 'test_wakeword_service.py'     # numpy only
python3 -I -m unittest discover -s tests -p 'test_wakeword_packaging.py'   # stdlib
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
6. That `MemoryDenyWriteExecute=yes` works with onnxruntime on aarch64. It is commented out
   until then.
7. Toast delivery to the control origin over the generated network drop-in.
