# SSH access

This page controls which computers can log in to the Mirror over SSH. Each computer uses its own key. Password login stays off, so a key is the only way in.

## Add a key

1. On your computer, show your public key:

   ```
   cat ~/.ssh/id_ed25519.pub
   ```

   No key yet? Make one with `ssh-keygen -t ed25519`, then run the command above.
2. Paste the whole line into **Public key** and select **Add key**.
3. Enter your Mirror password to confirm.

The key can log in straight away: `ssh mirror@` followed by the Mirror's address.

Paste only the `.pub` file. The page refuses anything else, including a private key.

## Accepted keys

- Ed25519 (recommended), ECDSA, and their security-key forms (`sk-…`).
- RSA of 3072 bits or more.
- One plain key per line. Keys with options such as `from=` or `command=` can't be added here.

## Remove a key

Select **Remove** next to the key and enter your Mirror password. The page warns you before you remove the last key added here. If the key file has no other lines, nobody can then log in over SSH until you add a key here again.

Lines in the key file that this page didn't add, such as a key with options, are kept as they are. The page counts them but can't change them.

## Check the Mirror's fingerprint

The first time you connect, ssh shows the Mirror's fingerprint and asks whether to trust it. Compare it with **This Mirror's fingerprint** on this page, and say yes only if it matches.

## What gets recorded

Every addition and removal is written to the owner audit log by its fingerprint. The key itself isn't stored in the log.
