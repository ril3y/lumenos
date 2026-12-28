# LumenOS UI — app platform & design concept

> Early concept (2026-12). The current app model (what works today, permission tiers,
> the signed package contract) is in `agents/skills/lumenos-apps/SKILL.md`.

LumenOS is not a single screen; it's a small **app platform** for the mirror.
The home view (clock + ambient scene + glanceable info) is itself composed of
apps, and everything the mirror shows — **Weather, Tides, Clock, Media, Settings** —
is a reusable app built on one shared interface and one component library.

## Why a platform
- Tides and Weather are **apps**, independently buildable/testable, not fields baked into one HTML file.
- A shared **component library** (panels, cards, toggles, list rows, buttons) means every app — especially **Settings** — looks and behaves consistently and is quick to build.
- New apps (calendar, surf report, now-playing, photos, home-automation) drop in without touching the shell.

## The app interface
Every app is a module exporting one object:

```js
export default {
  id: "weather",                 // unique
  title: "Weather",              // for launchers/settings
  icon: "cloud-sun",             // Lucide name
  surfaces: ["home-glance", "full"],   // where it can render
  mount(el, ctx) { /* build DOM once */ },
  update(ctx) { /* cheap, called on ctx change */ },
  unmount() { /* release timers/streams */ },
};
```

`ctx` (the shell passes it to every app) is the single source of truth:

```js
ctx = {
  time: Date,
  scene: "day" | "sunset" | "night",   // from the ambient-light sensor
  awake: boolean,                       // from the motion sensor
  conditions: { weather, tide },        // from lumenos-conditions.py
  sensors: { light: 0..1, presenceAge: s },
  settings: { ...user prefs },          // persisted
  emit(event, data),                    // app -> shell (e.g. request full surface)
};
```

Apps **never** talk to hardware or the network directly. The shell owns the
sensor/conditions polling and hands data down; apps that need live data (a media
player, a future surf API) declare a service and receive it through `ctx`. This
keeps apps sandboxable and the privacy surface in one place.

## Surfaces (how apps lay out on a mirror)
A mirror is mostly reflective, mostly glanceable, portrait. Surfaces:
- **home-glance** — compact, always-on tiles over the ambient scene (clock, weather line, tide curve). Respect the measured GC600 envelope: discrete layered surfaces, **no live full-screen blur**.
- **full** — an app takes the screen (Settings, a photo, a video). Opened by gesture/touch; auto-returns home on idle (ties to the motion sensor).
- **pip** — picture-in-picture video window composited over home (see `lumenos-compositor-design.md`); the HW path is the GC520 2D lane (`lumenos-gc520-enablement.md`).

## Component library (reusable interface)
Shared, themeable via the scene tokens (`theme.css`), in `widgets.css` + `apps/framework.js`:
- `Panel` / `Card` — glass container with scrim, title row.
- `ListRow` — label + value/control, for Settings and lists.
- `Toggle`, `Button`, `Segmented` — controls (Settings uses these).
- `Stat` — big number + unit (temp, tide height).
- `Icon` — Lucide outline set (one family throughout, per the design kit).
All sized for across-the-room legibility and touch/gesture targets.

## Settings (the first reusable-interface app)
Settings is the proof of the component library: scene mode (auto/day/sunset/night),
location (lat/lon/NOAA station for `lumenos-conditions.py`), idle-to-sleep timing
(feeds `lumenos-dim`), gesture on/off, units. It writes a persisted `settings`
object the shell merges into `ctx`.

## Build status / ownership
- **Shell + home-glance apps (clock/weather/tides) + sensor wiring**: baseline in `ui/lumenos-ui/` (this session).
- **App framework, component library, Settings app, full/pip surfaces**: codex-mirror-2, alongside `docs/lumenos-compositor-design.md`.
- **Gesture input → app navigation**: port the design-kit MediaPipe swipe into the shell.
- **HW overlay/PiP/rotation accel**: codex GC520 lane.
Nothing promotes to an on-mirror default until a user-watched, tone-first on-glass session passes.
