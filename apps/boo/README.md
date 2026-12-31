# Boo

Three sounds and one full-screen scare for the Mirror. Nothing plays by itself: each one
starts only when you press Play on the app's **Scares** tab in the owner site.

| Tile | What happens on the Mirror |
|---|---|
| Creaky door (3 s), Whisper (4 s), Thunder (5 s) | A card naming the app and the sound appears, then the sound plays. |
| Face in the glass (6 s) | The video fills the screen with a label on it saying what is playing, and its sound (the "sting", 5.9 s) plays with it. If the Mirror cannot play the video, it shows the still picture full screen with a simple animation instead, with the same label and sound. |

**Stop** is on the same tab, under "now playing". Everything also ends by itself: nothing
in this app is longer than 6 seconds, and the Mirror allows it at most 15.

The sting is not a tile. It is the sound of the face video, listed in `app.json` because a
video's sound is a bundled sound like any other.

## What it asks for

`display:card`, `display:stage` (the full screen), `media:play` and `panel` (its tab on the
owner site), and no exceptions: it never plays without the card or the label. If you leave
"use the full screen" unticked when you allow the app, the three sounds still work and the
face tile is switched off, with the reason shown.

It does not use the camera or the microphone, does not record anything, sends nothing
anywhere, and has no automatic triggers. Version 1.1.0 cannot do any of those: the Mirror
only gives an app what its manifest declares, and this one does not declare them.

The manifest says privacy **high** because that is what the first version said, and
asking for less does not quietly relabel an app. Changing the label needs its own review.

## How loud it is

`volumeMax: 0.5` means the Mirror halves every sample of every sound when it installs the
app, and the player only ever gets that halved copy. That is 6 dB quieter than the files in
`media/`, which peak at 70% of full scale, so on the Mirror they peak at 35%.

It is a ceiling relative to the Mirror's own volume, not a loudness in the room. The app has
no volume slider, and there is nothing under the ceiling to turn up or down: 0.5 is simply
the gain everything plays at. How loud that is depends on the Mirror's speaker volume.

## Updating from 1.0.0

1.1.0 is a different package, so the Mirror asks you to allow it again. What you allowed
for 1.0.0 does not carry over.

## Media and building

Every file in `media/` is made by `make-media.py`; see `MEDIA.md` for how, and for how the
sting is timed to the video. The package is built and published with `tools/apps/` (see
`tools/apps/README.md`): the builder takes only the files `app.json` names, so this page,
`MEDIA.md` and `make-media.py` are not in it. Tests use throwaway keys.

Nothing in this folder has been tried on a Mirror's speaker or screen by being committed
here. That is checked on the device after the package is installed.
