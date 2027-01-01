# Boo

Choose **Scares** in the owner site and press **Play** on a tile. Nothing plays automatically.
Use **Stop** under **Now playing** on the same tab, even when the Mirror shows no label.

| Tile | Default playback on the Mirror |
|---|---|
| Creaky door (3 s), Whisper (4 s), Thunder (5 s) | A card names the app and the sound before the sound plays. |
| Face in the glass (6 s) | The video fills the screen with a label and a 5.9-second sound called the sting. If video playback fails, the Mirror animates the still picture with the same label and sound. |

## What you can allow

Boo requests `display:card`, `display:stage` (full screen), `media:play` and `panel`
(the owner tab). If you leave full screen unchecked, the face tile stays disabled and
the three sounds still work.

Boo 1.2.0 requests two optional exceptions. Approve each separately with your Mirror
password. Leave both unchecked to keep the card and label.

- **Hide the full-screen label** (`stage-without-card`) removes the label from Face in
  the glass, including its animated fallback. This requires full-screen approval. The
  sting plays as part of that scare.
- **Hide the card for sounds** (`sound-without-card`) lets a sound play on its own
  without showing a playback card. The full-screen label stays visible unless you
  also approve the first exception.

Boo has no camera, microphone, recording, internet access or automatic triggers.
Its privacy classification remains **high**.

## How loud it is

The Mirror applies `volumeMax: 0.5` at installation. It halves every audio sample,
about 6 dB quieter than the files in `media/`. Peaks go from 70% to 35% of full scale.
The Mirror's speaker volume determines how loud it sounds in the room. Boo has no
volume slider. The longest scare lasts 6 seconds, within the 15-second limit.

## Updating from an earlier version

Version 1.2.0 (revision 3) requests new permissions. The owner must choose the
update on the Mirror and approve the new installation before playback. Earlier
grants do not carry over. Install the OS and Mirror software releases that support
these exceptions first.

## Media and building

The sting is bundled separately because the video references its sound by name.
It has no tile of its own. All media is unchanged from 1.1.0. See [MEDIA.md](MEDIA.md)
for how the files were made and how the sting is timed.

Build with [the app tools](../../tools/apps/README.md). Only the files named by
`app.json` go in the package. Tests use throwaway keys. Speaker and screen checks
require a separate test on the device.
