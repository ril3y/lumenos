# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
A household living with a repurposed Lululemon Mirror: the owner (Riley) and anyone passing by
or standing in front of it. Confirmed uses (2026-12-21), all four apply:
- **Glance in passing:** read a few words in 1–2 s from 1–3 m away.
- **Stand and read:** stop at about 1 m to read a list, news or email.
- **Watch video:** minutes of video or casting.
- **Workouts:** exercising in front of it at 2–3 m while it shows things.

## Product Purpose
LumenOS turns the Mirror into an owner-controlled, local smart mirror. The face shows the clock,
real weather and real tides by default, plus anything an agent the owner approves pushes to it
(news, email summaries, images, video, audio) through the typed display API. Success: the
Mirror stays useful as a mirror and readable from across the room, and agent content looks
native rather than like a web page.

## Positioning
A mirror that is also an agent display. Content arrives as typed data from the owner's own
agents (Hermes on zeus, or any client of the Mirror API/MCP) and is rendered by the Mirror's own
components. It is local-first: no vendor cloud, and audio and camera never leave the device.

## Operating Context
- **Hardware:** a 1080×1920 portrait LCD (panel mounted landscape and rotated by Weston) behind
  two-way mirror glass.
  - Active area is 529 × 941 mm, about 2.04 px per mm (~52 ppi).
  - The panel spans the full glass width and the **top ~70%** of its height. The bottom ~38 cm
    of glass is mirror only.
  - Black pixels read as mirror; lit pixels are seen through partially transmissive glass.
- **Viewing:** a standing person 1–3 m away. Adult eye level sits near the top edge of the panel,
  so the face's reflection falls in the panel's top band and the torso in its middle.
- **Runtime:** a WPE/Cog kiosk on Weston (kiosk-shell) with an etnaviv GC600 GPU on 4× Cortex-A53.
  Static HTML/CSS/JS, no build step, served locally.
- **Inputs:** ambient light picks the scene; camera motion presence wakes and sleeps the display.
  Bottom button. Voice (wake word on device) is planned. Camera gestures are not yet qualified.
  There is no touch.

## Capabilities and Constraints
- **Idle behaviour (decided):** *adaptive*. While idle, clock, weather and tides frame the edges and
  the centre stays reflective (dark). When an agent shows content, it takes over the screen
  until dismissed, by TTL, the button, voice or the agent.
- Agent content is typed data only (text, list, image/gallery, table, media, audio, notify), as
  defined in `docs/voice-and-agent-api.md` "Display API". Agent HTML/JS is never rendered.
- Answers are shown on screen; there is no text-to-speech (decided).
- Hardware video goes through the native media player (lumenos-media), not DOM video.
  Streaming from URLs is not built yet.
- The face must degrade gracefully: offline, stale data or missing sensors show
  "unavailable", never a crash.
- Undecided: whether scene backgrounds (Day/Sunset/Night) stay lit or become accents on a dark
  (reflective) field while idle.

## Brand Commitments
Name "LumenOS"; the existing wordmark and the three scenes Day (sea-glass), Sunset (sand) and
Night (black-blue + amber tide) from the design kit.

## Evidence on Hand
- Real weather (Open-Meteo) and NOAA tides for the owner's location.
- A live device screenshot of the current face (2026-12-21).
- No real agent content yet. Do not fabricate headlines or emails as if they were real; label
  any samples as samples.

## Product Principles
1. It is a mirror first when idle: never cover the owner's reflection without a reason.
2. Readable from across the room: size for 2–3 m glances and verify at 1 m reading.
3. Agents supply data, the Mirror owns the look: typed content only.
4. Local and private: nothing leaves the house unless the owner wired it to.
5. Calm by default: content appears on purpose and leaves on its own.

## Accessibility & Inclusion
Distance legibility is the main requirement: minimum type sizes are set by viewing distance, and
mirror glass dims everything, so contrast must be high. Do not rely on colour alone (the glass
shifts colour). Motion must be gentle, since the viewer may be exercising.
