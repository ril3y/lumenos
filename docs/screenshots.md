# Screenshots of the Mirror

## What it looks like

The idle face on a Mirror running LumenOS 0.6.1: the clock, greeting and date at the top left, current
weather at the top right, a five-day forecast and the tide curve along the bottom. The middle of the
screen stays dark, so it still works as a mirror.

<img src="images/face-idle.png" alt="LumenOS idle face: clock, weather, forecast and tides on a black background" width="360">

The location label under the tide curve has been removed from this picture.

## Taking your own

`scripts/debug/mirror-screenshot.sh` saves what the Mirror's display is showing. It is an
administrator diagnostic you run over SSH, not something apps or agents can do through the API.

```sh
MIRROR=mirror@192.168.1.50 scripts/debug/mirror-screenshot.sh face.png
MIRROR=mymirror scripts/debug/mirror-screenshot.sh face.png      # a Host alias from ~/.ssh/config
```

Settings:

| Variable | What it does |
|---|---|
| `MIRROR` | Required. The SSH target: `user@host` or a Host alias. |
| `MIRROR_SSH_CONFIG` | Optional. An SSH config file to use (`ssh -F`), for a key or `known_hosts`. |
| `MIRROR_SUDO` | `noninteractive` (default): `sudo -n`, needs passwordless sudo. `stdin`: `sudo -S`, reads the password from the script's standard input. `root`: the SSH user is already root. |

How it works:

- ffmpeg's `kmsgrab` reads the frame the display controller is scanning out, as root on the Mirror.
  It captures one scanout plane. On LumenOS that is the compositor's output (the face, cards and
  toasts). It is not a composition of every hardware plane or cursor.
- The PNG streams back over SSH. No file is written on the Mirror, and no display, compositor or
  configuration setting changes.
- The panel is 1920x1080 landscape and the compositor turns it to portrait (`transform=rotate-90` in
  `weston.ini`). The script reads that setting and saves the picture upright. An unknown transform is
  an error rather than a guess.
- It needs exactly one connected LVDS display and refuses if it finds none or several.
- Locally it writes to a private temporary file and keeps the picture only if the PNG passes a
  sanity check (signature and end marker). It never overwrites an existing file, directory or link,
  and a failed capture leaves nothing behind.
- The saved file is readable only by you (mode 0600) until you have checked it. Run
  `chmod 644 FILE` after redacting if you want to share it.
- `ffmpeg` is part of the LumenOS image.

## Before you share a screenshot

A screenshot shows whatever is on the screen: your location, calendar entries, messages from an
agent, or a camera preview if one is open. Check every image before you post it or commit it, and
crop or cover anything personal.
