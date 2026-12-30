# OS delta measurement prototype

`gear-cdc.c` and `os-delta-prototype.py` are experiments for comparing content-defined reuse of **regular image bytes**. They are not casync/desync implementations, not a deployed patch format, and not hardened input parsers. Do not install them in the image or run them on untrusted inputs as root.

The C scanner uses a deterministic Gear recurrence with minimum chunk length avg/4 and maximum avg*4. Python builds a fixed-width SHA256/length index and a pack of missing unique chunks, then reconstructs with bounded reads and per-chunk hashes. No input is loaded wholesale. The final reconstructed output must separately equal the release's exact SHA256.

Example (all paths are task-local):

```sh
cc -O3 -std=c11 -Wall -Wextra -Werror scripts/bench/gear-cdc.c -o "$DELTA_WORK/gear-cdc"
/usr/bin/time -v python3 -I scripts/bench/os-delta-prototype.py build \
  --scanner "$DELTA_WORK/gear-cdc" --old "$DELTA_OLD" --new "$DELTA_NEW" \
  --avg 65536 --work "$DELTA_WORK/cdc-65536"
/usr/bin/time -v python3 -I scripts/bench/os-delta-prototype.py apply \
  --scanner "$DELTA_WORK/gear-cdc" --old "$DELTA_OLD" \
  --index "$DELTA_WORK/cdc-65536/target.index" --pack "$DELTA_WORK/cdc-65536/missing.pack" \
  --out "$DELTA_WORK/restored.img"
sync -f "$DELTA_WORK/restored.img"
sha256sum "$DELTA_WORK/restored.img" "$DELTA_NEW"
```

Work directories/output names must be new. Construction transfer count includes its index, pack headers and record metadata. Do not compare these wire bytes with an index-free estimate of another format, and do not infer Mirror latency from a warm-cache workstation run.

The design's real casync measurement used locally extracted Debian casync 2 with `--what=blob-index --digest=sha256 --compression=zstd --chunk-size=16384:65536:262144`, an exact old root as `--seed`, and a local store containing **only** the newly required chunks. Extraction used `--reflink=no --seed-output=no --punch-holes=no`; the output matched the target SHA256. That existing format/result is separate from this prototype.

## Exact-base recipe (recommended device model)

`exact-base-recipe.py` replaces runtime CDC with a measurement-only deterministic
COPY/DATA recipe. Generation uses the same Gear scanner **on the build host only**
and coalesces adjacent source/destination ranges. Application imports only stdlib
modules and uses held regular fds, full seed/pack SHA256, complete preflight of
all pins/operations before any write or truncate, bounded pread/pwrite, fsync and
an exact final target SHA256. It is not installed or called by an updater.

```sh
python3 -I scripts/bench/exact-base-recipe.py generate \
  --scanner "$DELTA_WORK/gear-cdc" --seed "$DELTA_OLD" --target "$DELTA_NEW" \
  --average 4096 --directory "$DELTA_WORK/recipe-build1"
/usr/bin/time -v python3 -I scripts/bench/exact-base-recipe.py apply \
  --seed "$DELTA_OLD" --recipe "$DELTA_WORK/recipe-build1/recipe.json" \
  --pack "$DELTA_WORK/recipe-build1/literal.pack" \
  --pins "$DELTA_WORK/recipe-build1/pins.json" --out "$DELTA_WORK/recipe-output.img"
```

The benchmark's `pins.json` stands in for already admitted signed metadata; it
is not itself a signature or product trust anchor. In production the target pin
must come from verified slot.json. Compare recipe + raw literal-pack bytes as
network download; report COPY bytes separately as local reuse. Timings include
full seed hash, copy/output fsync and final hash; seed time is also reported
separately. Re-run generation into another fresh directory and compare all
three files byte for byte. `tests/test_os_delta_recipe.py` pins the pre-write
refusals with observed pwrite/ftruncate call counts. No Mirror performance or
stable rollout qualification follows from these workstation measurements.
