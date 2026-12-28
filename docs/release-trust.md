# Release trust: who signs LumenOS, what is checked, and how to use your own key

LumenOS is open source. Anyone can build it, fork it, and install their own builds. Signing
exists so a device or installer can tell **which publisher** made a release and that the bytes
are exactly the ones that publisher signed: not so that only one person can make releases.
Every check below uses a list of trusted keys that you can change without editing code.

## The short version

| You want to | Do this |
|---|---|
| Install an official release | Nothing. The installer and the Mirror trust the official key by default. |
| Check a release yourself | [Verify by hand](#verify-a-release-by-hand) with `ssh-keygen` and `sha256sum`. |
| Publish your own fork | [Make a key](#publish-your-own-fork), sign your releases with it, and ship its public half in your image. Your users [add it to lemonshatter](#trusting-a-key-in-lemonshatter) once. |
| Install a build you made yourself | Planned: an explicit [local build](#install-an-image-you-built-yourself) option in lemonshatter. |
| Replace a lost or leaked key | [Rotate](#rotate-or-revoke-a-key). |

## What is signed, and who checks it

There are three signed things. All use OpenSSH signatures (`ssh-keygen -Y sign`), each in its
own **namespace** so a signature made for one purpose can never be replayed for another.

| Signed file | Namespace | Checked by | Against |
|---|---|---|---|
| `release-statement.json` (release asset) | `lumenos-release` | the installer (lemonshatter), before it writes a Mirror | the installer's trust store |
| `image-stable.json` (OS update channel) | `lumenos-os-update` | the Mirror's `lumenos-os-update`, before it installs an OS/kernel update | `/usr/share/lumenos/update/allowed_signers` in the running image |
| UI channel (`stable.json`) | `lumenos-update` | the Mirror's `lumenos-update`, before it installs a UI update | the same file |

The official key:

```
lumenos-release  ssh-ed25519  SHA256:G7ULs/6eWoLg9N+76R3BkSqIh40qRXRRJPWPNl24fbs
```

Its public half is in two files in this repository:
- `release/allowed_signers` for installers, limited to `namespaces="lumenos-release"`;
- `services/lumenos-update/allowed_signers` for the device, limited to
  `namespaces="lumenos-update,lumenos-os-update"`.

The private half never enters git, a device, or a CI log.

### The release statement

`image/make-release-statement.py` writes it from a candidate (`image/make-candidate.py` output).
It names the release (repository, tag, version, asset) and binds, by exact size and sha256:

- the installer archive and its `release-manifest.json`, which pins every file in the archive;
- the candidate descriptor, embedded in full. Its bytes must be canonical JSON (sorted keys,
  two-space indent, ASCII, trailing newline), so a verifier re-serialises the embedded object
  that way and must get `candidate_descriptor_sha256`;
- for the A/B layout (`ab1`): `slot.json`, the slot build receipt, the kernel, device tree,
  initrd and root image, and the **host tool protocol** (`tool_protocol`, the sha256 of
  `tools/ab-1/closure.json`).

The script re-derives every value from the candidate's own bytes and refuses on any
disagreement: it stream-hashes every archive member against the manifest (exact inventory,
no duplicates, links or unsafe names), parses JSON strictly, and checks that the slot build
receipt names the same commit, tag, version, kernel, rootfs and files. It never signs and
never publishes. The statement itself is written as canonical JSON.

### What a signature does not do

A release signature selects **which image** to install. It does not let a publisher run new
code on the computer doing the install. The installer runs its partitioning and filesystem
tools only from its own bundled, reviewed set. The statement's `tool_protocol` must name a
protocol that the installed lemonshatter supports. If it doesn't, the installer stops and
says a newer lemonshatter is needed. Tool changes therefore ship as installer updates, which
are reviewed like any other code change. Ordinary releases need no installer update.

The Mirror's own updater also never downgrades: it refuses any version lower than the one it
runs and remembers versions that failed to boot. It accepts any higher version directly
(0.6.0 → 0.9.0 is fine). Hashes in a statement or channel pin exact bytes, not a sequence of
steps.

## Verify a release by hand

You need `ssh-keygen` (OpenSSH 8.1+), `sha256sum`, and `python3` or `jq`.

```sh
TAG=lumenos-os-0.6.0
BASE=https://github.com/ril3y/lumenos/releases/download/$TAG
curl -fLO $BASE/release-statement.json -fLO $BASE/release-statement.json.sig
curl -fLO https://raw.githubusercontent.com/ril3y/lumenos/main/release/allowed_signers

# 1. The signature: must print "Good "lumenos-release" signature for lumenos-release ..."
ssh-keygen -Y verify -f allowed_signers -I lumenos-release -n lumenos-release \
    -s release-statement.json.sig < release-statement.json

# 2. The statement names this tag.
jq -r '.tag, .asset, .archive.sha256' release-statement.json

# 3. The archive is exactly the signed bytes.
curl -fLO $BASE/$(jq -r .asset release-statement.json)
echo "$(jq -r .archive.sha256 release-statement.json)  $(jq -r .asset release-statement.json)" | sha256sum -c
```

Fetching `allowed_signers` from the same place as the release proves nothing on its own: check
its fingerprint against the one above, or against a copy you already trust:
`awk '{print $3, $4}' allowed_signers | ssh-keygen -lf -`.

## Publish your own fork

1. **Make a key**, kept off any device and out of git:
   ```sh
   ssh-keygen -t ed25519 -C my-lumenos-release -f ~/.config/lumenos-update/my-release-ed25519
   ```
2. **Ship its public half in your image.** Replace the key in
   `services/lumenos-update/allowed_signers` with yours (keep
   `namespaces="lumenos-update,lumenos-os-update"`). This is what lets your Mirrors accept
   your OTA updates. Point the update channel at your repository: `OS_CHANNEL_URL` in
   `services/lumenos-ab/os-update.conf` (baked into the image), or per device in
   `/etc/lumenos/update.conf`, which overrides any key.
3. **Replace `release/allowed_signers`** with your key and `namespaces="lumenos-release"`, so
   your users can fetch it from your repository.
4. **Build and sign each release:**
   ```sh
   image/make-candidate.py --build WORK --out cand --source-commit "$(git rev-parse HEAD)" \
       --tag my-os-1.0.0 --repository me/lumenos
   image/make-release-statement.py --candidate cand --version 1.0.0 --out release-statement.json
   ssh-keygen -Y sign -f ~/.config/lumenos-update/my-release-ed25519 -n lumenos-release release-statement.json
   scripts/make-os-channel.py ...    # the OTA channel, signed with -n lumenos-os-update
   ```
   Publish the archive, `release-statement.json`, `.sig`, and the channel files as release
   assets.
5. **Your users trust your key once** in lemonshatter ([below](#trusting-a-key-in-lemonshatter)).
   After that every release you sign installs without rebuilding anything.

In your fork's image you may keep the official key alongside yours in its `allowed_signers`
files, or remove it. Each key is a line in a file. (The installer itself always trusts the
built-in official key; removing it there is not supported yet.)

## Trusting a key in lemonshatter

> **Status:** being built in lemonshatter now. The first signed version trusts the
> compiled-in official key plus root-managed files in `/etc/lemonshatter-trust.d/`, as below.
> A **Settings → Release keys** screen, revoking the official key, and the local-build option
> come later. lemonshatter builds up to r326 still admit only the release compiled into them,
> and r351–r352 looked in `/etc/lemonshatter/trust.d/` (see [why it moved](#why-not-etclemonshatter)).

lemonshatter trusts:

| Key | Who manages it |
|---|---|
| the official LumenOS key | built into lemonshatter (fingerprint above) |
| `/etc/lemonshatter-trust.d/<name>.allowed_signers` | you, as root: one file per extra publisher |

To add a publisher, compare their key's fingerprint with one they published
(`awk '{print $3, $4}' fork.allowed_signers | ssh-keygen -lf -`), then, as root:

```sh
install -d -m 0755 -o root -g root /etc/lemonshatter-trust.d
install -m 0644 -o root -g root fork.allowed_signers /etc/lemonshatter-trust.d/fork.allowed_signers
```

Each key line must be exactly

```
lumenos-release namespaces="lumenos-release" ssh-ed25519 <key>
```

Blank lines and lines starting with `#` are allowed. To stop trusting a publisher, delete their
file.

If anything below is wrong, lemonshatter refuses **every** signed release, the official one
included, and says why. It never skips a bad file and never falls back to the official key alone:
- a file, `/etc/lemonshatter-trust.d` or `/etc` is not owned by root, is writable by group
  or others, or is a symlink;
- the directory or a file cannot be read (and the directory searched) by both your normal
  user, which runs the app, and root, which runs the installer. The `0755` directory and `0644`
  files above are the recommended way to do that;
- a file is hard-linked, is not a regular file, or changes while being read;
- a line has any other shape: other options, a validity window, a certificate, another key
  type, or several principals or namespaces;
- the same key appears twice;
- there are more than 32 files, 64 keys, 16 KiB in one file or 128 KiB in all.

File names must be `<letters, digits, . _ ->.allowed_signers` and must not start with a dot.
Other files in the directory are ignored. If `/etc/lemonshatter-trust.d` does not exist, only
the official key is trusted.

### Why not `/etc/lemonshatter`?

`/etc/lemonshatter` holds lemonshatter's private recovery and probe configuration and must stay
`root:root 0700`. Release keys are public and are checked by the app running as you, before any
administrator prompt, so they need a directory you can read. Do not loosen `/etc/lemonshatter`
to make trust work.

If you created `/etc/lemonshatter/trust.d` for r351–r352, copy each key file you still want, as
root, and check its fingerprint again before relying on it:

```sh
install -d -m 0755 -o root -g root /etc/lemonshatter-trust.d
install -m 0644 -o root -g root /etc/lemonshatter/trust.d/fork.allowed_signers /etc/lemonshatter-trust.d/
awk '{print $3, $4}' /etc/lemonshatter-trust.d/fork.allowed_signers | ssh-keygen -lf -
```

Then remove only the old copies you moved (`rm /etc/lemonshatter/trust.d/fork.allowed_signers`)
and remove the old directory with `rmdir /etc/lemonshatter/trust.d` once it is empty. Leave
anything else in `/etc/lemonshatter` alone.

Every completed install records the statement's sha256 and the fingerprint of the key that
actually verified it, so you can later see which publisher's release a Mirror got.

## Install an image you built yourself

> **Status:** planned, not yet in lemonshatter.

For testing your own unsigned build, lemonshatter will have **Install a local build** (or
`--local-build DIR`). It will still check that the build is internally consistent: the archive
against its own manifest, the slot files against `slot.json`, and a supported host tool
protocol. It will show "unsigned local image", ask for administrator approval, and record the
install as unsigned. Nothing about this weakens the signed path for anyone else.

## Rotate or revoke a key

- **Planned rotation:** add the new public key next to the old one in both `allowed_signers`
  files and release an image signed with the **old** key. Once Mirrors run that image, sign
  with the new key and remove the old line in the next release.
- **Lost or leaked key:** a Mirror trusts whatever is in its running image, so the only way to
  move it to a new key is an update signed with a key it already trusts, or a reinstall with
  lemonshatter. If the key leaked, publish the replacement key and its fingerprint from the
  repository, tell users to delete the old key's file in `/etc/lemonshatter-trust.d`, and reinstall affected
  Mirrors. (Revoking the built-in official key needs a lemonshatter update until revocation
  support exists.)

## Maintainer checklist (official releases)

1. Build, `make-candidate.py`, review.
2. `make-release-statement.py`; check the printed tag, version and sha256.
3. Sign on the offline machine: `ssh-keygen -Y sign -f ~/.config/lumenos-update/lumenos-release-ed25519 -n lumenos-release release-statement.json`.
4. [Verify by hand](#verify-a-release-by-hand) against `release/allowed_signers` before you
   upload.
5. Publish the assets to the immutable tag, then move "latest". Never point "latest" back at
   an older release, and never re-upload different bytes under an existing tag.
