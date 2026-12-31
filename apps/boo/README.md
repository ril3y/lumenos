# Boo — three scare sounds

Version 1.0.1 is the audio-only edition: Creaky door (3 seconds), Whisper (4 seconds),
and Thunder (5 seconds). You choose a sound in the owner site's **Sounds** tab. A platform
card appears on the Mirror before playback, and now-playing provides Stop. There are no
automatic triggers, full-screen video, reaction recording, camera or microphone permissions.

It is **quiet by design**: `volumeMax: 0.25` scales the committed PCM samples relative to
system volume. It is not an absolute loudness limit. Acceptance must record whether the
creak is audible at the owner's normal system volume; this source change makes no
speaker or physical-card qualification claim.

The package declares exactly `display:card`, `media:play` and `panel`, with no exceptions.
Only `app.json`, `panel.json`, the three WAVs, `files.json` and `files.json.sig` belong in
its signed archive. The existing video/poster and media-generation source remain in this
repository for future work, but the builder selects only files named by the manifest.
Nothing here enables native stage, camera or microphone recording.

## Privacy and permissions

The manifest retains the existing **high** privacy classification for review; reducing
permissions does not silently relabel an installed app. Proposed owner-facing explanation
for this edition: “Plays three bundled sounds when you press Play. It does not use the
camera or microphone, record reactions, or send recordings anywhere.” The manifest's
summary states these limits today. A future classification change requires its own review.

Updating an older Boo creates a fresh installation identity and pending consent. Previous
grants and prepared actions do not authorize this package. No-card or stage requests are
refused; this edition cannot inherit either permission from the full app design.

## Release and acceptance

Use the existing app builder/store tools; publisher and store signatures are mandatory.
Tests use throwaway keys. Version/tag/package bytes are immutable; verify 1.0.1/revision 2
is unused immediately before signing, and choose the next unused identity if necessary.
App and index releases must keep GitHub Latest off and preserve the OS Latest release.
Read back the complete signed package before exposing it through a higher index revision.

This source PR does not publish an app, install it or play a sound. After package review,
inspect Apps and its card/Stop flow without sound first. The separately authorized quiet
speaker test should play one creak with the platform card visible, confirm Stop and bounded
retirement, and record audibility. Video/camera/no-indicator permissions belong to a later
version and fresh consent, never this edition.
