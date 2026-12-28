# Screenshots of the Mirror

## What it looks like

The idle face on a Mirror running LumenOS 0.6.1: the clock, greeting and date at the top left, current
weather at the top right, a five-day forecast and the tide curve along the bottom. The middle of the
screen stays dark, so it still works as a mirror.

<img src="images/face-idle.png" alt="LumenOS idle face: clock, weather, forecast and tides on a black background" width="360">

The location label under the tide curve has been removed from this picture.

## Taking your own

`scripts/debug/mirror-screenshot.sh` saves exactly what the Mirror is showing:

```sh
scripts/debug/mirror-screenshot.sh                 # writes mirror-YYYYMMDD-HHMMSS.png
scripts/debug/mirror-screenshot.sh face.png        # or a name you choose
MIRROR=mirror@192.168.1.50 scripts/debug/mirror-screenshot.sh
```

How it works:

- It reads the frame the display controller is sending to the panel (DRM/KMS, via ffmpeg's
  `kmsgrab`). Everything on the glass is captured: the face, cards, toasts and anything the
  compositor draws.
- Nothing on the Mirror changes. It needs no debug build, no compositor restart and no browser
  tooling.
- The panel is 1920x1080 landscape and the compositor turns it to portrait
  (`transform=rotate-90` in `weston.ini`). The script reads that setting and saves the picture
  upright at 1080x1920.
- It finds the connected LVDS display by name, not by a fixed DRM card number.

Requirements:

- SSH access to the Mirror. Pass extra options in `SSH_OPTS`, for example a key or a
  `known_hosts` file.
- Root on the Mirror, used only for the capture. The default is `sudo -n` (passwordless sudo).
  With a terminal, set `SUDO=sudo` to be asked for the password.
- `ffmpeg` on the Mirror. It is part of the LumenOS image.

## Before you share a screenshot

A screenshot shows whatever is on the screen: your location, calendar entries, messages from an
agent, or a camera preview if one is open. Check every image before you post it or commit it, and
crop or cover anything personal.
