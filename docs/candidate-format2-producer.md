# Candidate format 2 producer

The producer supports an explicit `--installer-format 2` for offline evaluation. The default remains format 1. This implements the LumenOS producer side of [the format design](candidate-format2-design.md); it does not implement installer support or change any existing pinned release.

**Format 2 cannot be published by `image/publish-candidate.sh`.** The script refuses before any external release/network tool. There is no environment flag or descriptor field to enable it. A separately reviewed lemonshatter bridge and finite installed host-tool protocol policy must ship before that gate can change. A valid installer signature or OS channel does not clear the compatibility gate.

For a new full build, pass the same fixed repository and tag to bundle and candidate creation:

```
scripts/build-system.sh --mode image --installer-format 2 \
  --repository OWNER/REPO --tag NEW_TAG --version X.Y.Z \
  --gc520-sdk SDK --control-dist CONTROL --wakeword-models MODELS --work WORK
python3 -I image/make-candidate.py --build WORK --out NEW_OUT \
  --repository OWNER/REPO --tag NEW_TAG --source-commit COMMIT --installer-format 2
```

These are build recipes, not publication or device commands. The format selection must be explicit at both steps: an existing format-1 bundle is not silently converted, and format 2 requires a fresh full A/B slot. Derived images and `--without-slot` do not gain format-2 support. Output directories remain new. The archive basename remains `lumenos-mirror-TAG.tar`.

The schema-2 manifest lists the actual tar files, including `image/external-ab-slot.json`, `image/ab-slot-build.json`, generic image/kernel receipts and tool provenance. It contains zero `image/ab-slot/` entries. Flat candidate files live separately in `ab-slot/`; they are hashed against the archive-authenticated external metadata. No flat file is appended to the archive manifest. The metadata pins exactly slot.json, Image, imx8mm-mirror.dtb, initrd and root.img from this repository/tag/version/source. It contains no URL or host-code location and does not pin the outer archive, avoiding a hash cycle.

`image/make-release-statement.py` explicitly dispatches descriptor/manifest schemas 1 and 2. Format 2 emits a schema-2 installer statement with the same namespace/principal and explicit ab1 pins. The statement's canonical embedded descriptor stays `published:false`; the producer never rewrites signed descriptor bytes. The external kernel release is the A/B kernel, equal to the slot/statement kernel and the descriptor's generic base kernel plus `-ab1` (the existing slot relation). It is not silently equated with the generic kernel.

`make-os-channel.py --candidate` re-admits schema-2 archive inventory, external metadata, receipt and all five flat files before producing the unchanged schema-1 OS channel/slot binding. `prepare-os-release.py` uses that admission and the existing verifier. No updater, signature provider or target protocol changes are needed for this producer format.

An already signed candidate can be checked offline with `image/plan-candidate-format2.py NEW_OUT --version X.Y.Z [--channel-dir CHANNEL_OUT]`. It checks the canonical installer statement and existing `lumenos-release` signature, rechecks all candidate pins, and enumerates archive, download record, frozen descriptor, informational slot descriptor, installer statement/signature, five flat files and optional signed OS channel/delta assets with aggregate bytes. It never signs, uploads or authorizes publication. Production defaults use `release/allowed_signers`; tests use only owned throwaway keys. The asset plan is an informational snapshot, not installer authority or a future publication transaction.

Tests retain a byte-for-byte legacy exporter golden fixture produced at e005132, compare deterministic schema-2 generations, admit real package/tar/statement/channel fixtures, verify owned real signatures, and reject mixed/unknown schemas, extra/duplicate fields, bad release/receipt/source pins and changed/missing/symlink/hardlink flat inputs. A blocked publisher test proves neither gh nor curl is invoked. These host fixtures do not qualify the installer bridge, factory writer, complete publication transaction or real hardware.

The format-2 publisher transaction is still **not implemented**: draft creation, complete upload, every-asset readback and frozen descriptor publication are a separate required piece after the installer bridge/tool table ships. The safe refusal in this producer does not satisfy that transaction. The existing format-1 publisher's post-sign `published` rewrite is unchanged and is not a pattern for format 2.
