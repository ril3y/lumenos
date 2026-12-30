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
