# App packages and the store

Two small tools, standard-library Python only (3.11+) plus `ssh-keygen`:

- `lmapp-build.py` makes a signed app package (`.lmapp`) from an app folder, and checks one.
- `store-index.py` makes the signed store index that Mirrors read.

The rules they follow are in `docs/app-store.md` (§3 packages, §4 manifest, §11 stores) and
`mirror-notes/contracts/apps-v1.md`. The Mirror runs its own, stricter checks
(`services/lumenos-control/server/apps_package.py`); these tools only make sure you never
publish something it will throw away.

## For an app author

1. Make a folder under `apps/`, named after your app id (look at `apps/boo/`):

   ```
   apps/myapp/
     app.json      the manifest (schema 2)
     panel.json    optional: the tabs your app adds to the owner page
     media/        every sound, video and poster that app.json names
   ```

   Sounds are WAV (PCM 16-bit, 44.1 or 48 kHz, mono or stereo). Videos must use the
   qualified recipe in `scripts/media/make-demo-assets.py` (1080x1920, 60 fps, High@4.2);
   ship the `.mp4` only. Posters are WebP or JPEG, at most 512 KiB. Make your media with a
   script in your folder, like `apps/boo/make-media.py`, so anyone can rebuild it.

2. Make a throwaway key to try things out. Never use the real publisher key for testing:

   ```
   ssh-keygen -t ed25519 -N '' -C test -f /tmp/test-app-key
   ```

3. Build the package. Its name must be `<id>-<version>.lmapp`:

   ```
   python3 -I tools/apps/lmapp-build.py apps/myapp --key /tmp/test-app-key --out myapp-1.0.0.lmapp
   ```

   It prints the package's `sha256` and the `declaration_sha256` (the sha256 of `app.json`).
   It refuses to build if a file is missing, a name is odd (only `a-z 0-9 . _ - /`, no `..`),
   there are more than 64 files, or the total is over 64 MiB.

4. Check it the way a Mirror checks the envelope:

   ```
   echo "lumenos namespaces=\"lumenos-app\" $(cut -d' ' -f1,2 /tmp/test-app-key.pub)" > /tmp/signers
   python3 -I tools/apps/lmapp-build.py --verify-only myapp-1.0.0.lmapp \
       --allowed-signers /tmp/signers --publisher lumenos
   ```

   `ok myapp 1.0.0` means the signature, the file list and every file's hash are right.

5. Open a pull request with your folder. Anything that needs a new capability gets a
   maintainer review first.

## For the publisher (making a store release)

You need two keys, both kept offline: the **publisher key** (signs packages, namespace
`lumenos-app`) and the **store key** (signs the index, namespace `lumenos-store`). Neither is
the OS release key. The publisher's public key goes in `apps/publishers.json`; the store's
public key ships in the image at `/usr/share/lumenos/apps/allowed_signers`.

Every release here is published with **Latest off**, so the OS update channel keeps pointing
at the newest `lumenos-os-*` release. Check that before and after each step.

1. Note which release is Latest now. It must be a `lumenos-os-*` release:

   ```
   gh release list -R ril3y/lumenos --json tagName,isLatest -q '.[] | select(.isLatest) | .tagName'
   gh release view <that tag> -R ril3y/lumenos --json tagName,isLatest
   ```

2. Build every package with the publisher key into one folder, e.g. `dist/`:

   ```
   python3 -I tools/apps/lmapp-build.py apps/boo --key <publisher key> --out dist/boo-1.0.0.lmapp
   ```

3. Build and sign the index. `--revision` must be higher than the last published one, or
   Mirrors refuse it:

   ```
   python3 -I tools/apps/store-index.py --packages dist --publishers apps/publishers.json \
       --revision <N> --base-url https://github.com/ril3y/lumenos/releases/download \
       --out dist/index --sign-key <store key>
   ```

   It checks each package against its publisher's key and refuses two packages with the
   same app id.

4. Publish each package on its own release, never moved once made:

   ```
   gh release create app-boo-1.0.0 dist/boo-1.0.0.lmapp -R ril3y/lumenos \
       --latest=false --title "Boo 1.0.0" --notes "App package"
   ```

5. Publish the index on the moving `app-index` release (create it once, then replace its
   two files):

   ```
   gh release create app-index dist/index/index.json dist/index/index.json.sig -R ril3y/lumenos \
       --latest=false --title "App store index" --notes "Signed LumenOS store index"
   # later revisions:
   gh release upload app-index dist/index/index.json dist/index/index.json.sig -R ril3y/lumenos --clobber
   ```

6. Run step 1 again. Latest must still be the same `lumenos-os-*` release. If it moved, put
   it back right away (`gh release edit <os tag> --latest`) and tell the team.

The index URL a Mirror reads is
`https://github.com/ril3y/lumenos/releases/download/app-index/index.json`.
