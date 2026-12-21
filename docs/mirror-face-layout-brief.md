# Mirror face: layout and widget brief (shape, 2026-12-21, awaiting Riley's confirmation)

Product truth lives in `ui/lumenos-ui/PRODUCT.md`. This brief covers the zone grid, the type scale,
and widget and card sizes for the idle face and for agent content (the Display API in
`voice-and-agent-api.md`). It is a plan only; nothing is built yet.

## 1. Job and audience
- One face, four uses: glancing in passing (1–3 m, 1–2 s), standing to read (~1 m), watching
  video, and workouts (2–3 m).
- Mode: Operate/Read hybrid, so precision and legibility come before expression.
- The **idle** face is an ambient frame around the viewer's reflection. **Stage** mode is a
  full-screen takeover for content an agent pushed.

## 2. Physical facts that drive every number
- Canvas: 1080 × 1920 px, which is 529 × 941 mm, so **1 mm ≈ 2.04 px**.
- The panel fills the top ~70% of the glass. Adult eye level is near the panel's top edge, so the
  face's reflection falls in the **top band, centre** and the torso in the middle field.
  A face reflects at half size, about 8 cm or ~165 px wide.
- The glass dims and shifts colour:
  - high contrast; no thin weights under 64 px;
  - colour is never the only signal;
  - black = mirror, so idle backgrounds stay dark.

## 3. Grid
- Outer safe margin is **60 px (≈29 mm)** on all sides. Content box: 960 × 1800.
- 12 columns of 58 px with 24 px gutters. Column *n* starts at x = 60 + (n−1)·82.
- 8 px vertical rhythm.

## 4. Type scale (one family; cap height ≈ 0.7 em; distance = comfortable reading)

| token | size | cap height | readable to | use |
|---|---|---|---|---|
| display | 160 px | ~55 mm | 10 m+ | idle clock |
| hero | 120 px | ~41 mm | 8 m | current temperature, big numbers |
| title | 64 px | ~22 mm | 4 m | card and stage titles |
| glance | 48 px | ~16 mm | 3 m | idle values, list headlines in glance size |
| read | 36 px | ~12 mm | 2 m | body text and list rows in read size |
| meta | 28 px | ~10 mm | 1.5 m | source, time, captions. **Floor: nothing smaller.** |

Body measure at 36 px over 960 px is about 45–50 characters per line.

### Text size setting (Riley, 2026-12-21: reads row 5 / 36 px at 2 m; wants this adjustable)
- The ladder is a set of **tokens times one scale factor**. The setting has four steps: Compact 0.85, **Default 1.0**, Large 1.25, Extra large 1.5. It lives on the settings page, with a voice command ("bigger text") later.
  At **Auto**, the factor follows the viewer's distance, estimated on the device from the presence camera (face size); nothing leaves the Mirror. Auto lands after the presence camera is qualified.
- The 28 px floor scales with the factor. Text never shrinks below the chosen size to fit.
- When content does not fit at the chosen size, apply these in order:
  1. Show fewer items (a list in glance size goes 5, then 4, then 3 rows; a table drops its lowest-priority columns, so agents mark a priority per column).
  2. Clamp lines with an ellipsis (headline 2 lines, body to its card height).
  3. Page (dots plus auto-advance).

  Full text is always one step away: next page, or the QR code.
- Top band at Large or bigger: the clock and weather keep their positions, and the face gap (columns 6–8) stays reserved. The greeting and date drop before anything enters the gap.
- Every layout is tested at all four factors with the longest realistic content (renderer tests).

## 5. Idle face (adaptive: the frame around the reflection)

```
y=0    ┌───────────────────────────────────────────────┐
       │ margin 60                                      │
       │ CLOCK (cols 1–5)    ·reflection·   WEATHER     │
       │ 10:21  display 160  ·  gap ≈270px·  (cols 9–12)│
       │ Good morning (glance 48)  cols 6–8 │ 67° hero   │
       │ Monday, Dec 21 (read 36)    clear  │ Overcast   │
y≈440  ├────────────────────────────────────┴───────────┤
       │ TOAST LANE (cols 6–12, y 460–700, ≤3 stacked) │
       │                                                │
       │            MIDDLE FIELD (y 440–1440)           │
       │      dark = mirror: the torso reflection.      │
       │       No widgets. Reserved for the Stage.      │
y=1440 ├────────────────────────────────────────────────┤
       │ FORECAST STRIP 5 days, cols 1–12, 160 px       │
       │  Today  Tue  Wed  Thu  Fri   (read 36, glance 48 hi/lo)
       │ TIDES curve, cols 1–12, ~200 px; "High 9:59 PM" glance 48
       │ NOW-PLAYING chip (only while audio plays) 120 px│
y=1860 └────────────────────────────────────────────────┘
```

- **Top band (eye level, 0–440):** where people look. Clock on the left (cols 1–5) and weather now
  on the right (cols 9–12), with cols 6–8 left clear for the face reflection.
- **Middle field (440–1440, about 49 cm):** empty while idle, so the mirror is a mirror. This is
  what makes "use all the space" and "stay a mirror" compatible: the field is the Stage's home.
- **Bottom band (1440–1860, waist height):** the detail rows (forecast, tides, now-playing). They
  stay readable from 1 m and their headline numbers from 3 m.
- This replaces today's layout. Its weather table sits in the middle of the reflection, the tides
  sit in a corner, and large areas are unused (device screenshot, 2026-12-21).

## 6. Placement (Riley, 2026-12-21: the screen is not taken over every time; the API supports any size)
Each show call has an optional `placement`; the agent picks it, otherwise the type's default applies:
- `toast`: the toast lane (default for notify).
- `card`: a panel in the middle field, sized to its content (up to 960 × 1000), with clock, weather and tides still visible. **This is the default for text, list, table, image and audio.**
- `half`: the bottom half of the middle field plus the bottom band (y 940–1860); the top band stays.
- `stage`: the full takeover below (default only for video).

Several cards can be up at once. A new one stacks above the others in the middle field and the oldest is dropped when there is no room.

## 6b. Stage (full takeover, when placement=stage)

- The header compacts to a **160 px strip**: clock in title size 64 on the left, temperature in
  glance size 48 on the right. Context is kept and the face area is intentionally covered.
- The Stage is **x 60–1020, y 200–1860 (960 × 1660)**.
- A 4 px TTL hairline runs across the top of the Stage. Dismiss with the button, voice "close",
  the agent, or the TTL; the face then returns to idle with a 400 ms fade.
- Every card has a **size** hint, `glance` (3 m, workouts) or `read` (1 m). Default: glance for
  ≤5 items or short text, read otherwise.

| card | glance layout | read layout | overflow |
|---|---|---|---|
| text | title 64, body 48, up to ~14 lines | title 64, body 36, up to ~32 lines | auto-pages every 12 s, page dots |
| list (news, email) | 5 rows: headline 48 (≤2 lines), meta 28 | 7 rows: headline 36–44 (≤2 lines), meta 28; optional thumb 160 px in cols 10–12 | next page every 10 s |
| list item link | a 120 px QR at the row end (scan to open on a phone); never opened on the Mirror | same | n/a |
| image | fit within 960 × 1440, caption 36 | same | gallery: 2-column grid of 468 px tiles, or a slideshow at 8 s |
| table | ≤4 columns, cells 48, ~12 rows | ≤6 columns, cells 36, header 36 bold, ~20 rows | pages |
| media (video) | 16:9: the native player plane at 1080 × 608 full-bleed at y 200, title 48 and source 28 below; portrait video: the full Stage | same | the UI only reserves the rectangle; lumenos-media draws it |
| audio | large card: art 480, title 64, artist 36, progress bar | same | when idle, shrinks to the bottom-band now-playing chip |
| notify | toast lane: cols 6–12, 120 px, text 36, icon, auto-dismiss 8 s, ≤3 stacked | same | the oldest drops off |

## 7. States
- Idle with data, conditions unavailable ("Weather unavailable" in glance size, never blank), asleep
  (all dark), Stage active, Stage paging, Stage expiring, video playing (UI dims around the player
  plane), and audio playing in idle (chip).
- Loading: the Stage appears only when the content is ready. No spinners on a mirror; images that
  fail to load show a meta-size caption instead.
- Motion: fades and short slides of 300–500 ms; nothing flashes or zooms (workout safety).

## 8. Open decisions (the builder must not invent these)
1. **Scene backgrounds:** should Day/Sunset/Night stay lit while idle (the face reads as a screen)
   or become accents on black (the face stays a mirror)? Recommendation: accents on black while
   idle; lit backgrounds are allowed in the Stage.
2. **Distance sizing:** pick glance or read per card from the agent's hint, or automatically from
   camera presence (face size as a distance estimate)? v1 uses the agent hint plus a setting.
3. **Verification:** before building widgets, show a **calibration page** on the Mirror: the
   type ladder 160/120/64/48/36/28 plus the zone outlines. Riley reads it from 1, 2 and 3 m with
   the room lit as usual, and those results fix the scale.
