# Try a face build on your Mirror (developer channel)

Skip GitHub: build the face software on your computer, serve it over your home
network, and install it from the Mirror's Updates page. Builds are still signed, by
a key you make, and their versions say `dev`.

Phase 1 covers the face software (UI) only. Operating system builds come later.

## You need

- this repo and a `lumenos-ui` checkout
- `python3`, `openssl` and `ssh-keygen`
- a fixed address for your computer on the Mirror's network, e.g. `192.168.1.50`

## 1. Make a developer key (once)

```sh
mkdir -m 700 -p ~/.config/lumenos-dev
ssh-keygen -t ed25519 -N '' -C lumenos-dev -f ~/.config/lumenos-dev/dev-ed25519
cat ~/.config/lumenos-dev/dev-ed25519.pub        # you paste this into the Mirror
```

Never use the LumenOS release key. The tools refuse it.

## 2. Make the server certificate (once)

```sh
scripts/dev/serve-dev-channel.py init-pki --dir ~/.config/lumenos-dev/pki --host 192.168.1.50
```

It prints the certificate fingerprint and where the CA certificate is. Keep this
folder private and outside the served folder.

## 3. Publish a build

```sh
scripts/dev/dev-release.py ui --init \
  --ui-source ../lumenos-ui \
  --version 0.7.0-dev.20261228.1 --revision 1 \
  --server https://192.168.1.50:8443/ \
  --dest ~/lumenos-dev/served \
  --key ~/.config/lumenos-dev/dev-ed25519
```

Or `make dev-release UI_SOURCE=../lumenos-ui VERSION=… REVISION=… SERVER=… DEST=… KEY=…`.

- `--init` is only needed the first time, for a new or empty folder.
- Each publish needs a higher `--revision`. Re-running the same command changes nothing.
- A version is never rebuilt with different contents. After a code change, raise the
  last number: `0.7.0-dev.20261228.2`.
- The command lists every file it published with its SHA-256.

## 4. Serve it

```sh
scripts/dev/serve-dev-channel.py serve --root ~/lumenos-dev/served \
  --cert ~/.config/lumenos-dev/pki/server.pem --key ~/.config/lumenos-dev/pki/server.key \
  --bind 192.168.1.50
```

It serves only the published channel and builds, over HTTPS, and nothing else.

## 5. Point the Mirror at it

On the owner site: **Updates → Update settings → Developer channel**.

1. Turn on **Use the developer channel** and **Take display software builds from a build server**.
2. **Channel address:** `https://192.168.1.50:8443/ui/channel.json`
3. **Signing key:** the `.pub` line from step 1.
4. **Build server certificate:** the CA certificate from step 2 (`ca.pem`; `fingerprint --ca …/ca.pem` prints it).
5. **Certificate fingerprint:** copy it from your terminal, not from the Mirror page. The Mirror
   refuses the certificate if the two differ.
6. Save, then use **Check now** and **Install** on the display software panel.

Developer builds never install on their own. The certificate is used only for this
server; it is not added to the Mirror's trusted certificates. Turning the channel off
switches back to official updates; the installed build stays until you install another.

See `docs/developer-channel-layout.md` for the served folder layout and URL map.
