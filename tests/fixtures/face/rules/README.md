# Face page-selection vectors (schema 2 rules)

Committed 2026-12-22. Source: `mirror-notes/face-pages-spec.md` section 2 as amended by section 8.3.
Every implementation of the selector must give exactly `expect` for every case: the server
(`services/lumenos-control/server/face.py` `active_page`), the owner editor
(`server/site/face-model.js` `activePage`) and the renderer (UI repo `apps/face-rules.js`).

## File format

```json
{"description": "...", "face": "pages/valid/three-pages.json", "rules": {...optional...},
 "cases": [{"name": "...", "rules": {...optional...},
            "localTime": {"epochS": 1797786000, "tz": "America/New_York", "day": 0, "minute": 720, "clockValid": true},
            "presence": {"state": "present", "monoS": 1000, "generation": "g1", "lastMotionAgeS": 5},
            "latch": null,
            "expect": {"page": "hello", "asleep": false, "why": "motion",
                       "nextLatch": {"generation": "g1", "eventMonoS": 995, "deadlineMonoS": 1055},
                       "nextBoundary": 1260}}]}
```

`face` is a path relative to `tests/fixtures/face/`. The rules used are the case `rules`, else the
file `rules`, else the face's own `rules` (an override replaces the whole `rules` object).

## Inputs

- `localTime`: `epochS` (UTC seconds) and `tz` (the Mirror's configured IANA zone, never the
  editor browser's) are the source; `day` (0 = Sunday .. 6) and `minute` (0-1439, local wall
  clock) are what `epochS` reads as in `tz`. Implementations must also check that they derive the
  same `day`/`minute` from `epochS` + `tz` (Python `zoneinfo`, JavaScript `Intl.DateTimeFormat`).
  The selector itself uses `day`, `minute` and `clockValid` only. `clockValid` false means the
  Mirror clock is not credible yet (the server's `clock_ready()`).
- `presence`: `state` is the sensor tri-state `present | absent | unknown`; `monoS` is the
  caller's boot-bound monotonic now in seconds; `generation` names the daemon/source generation;
  the last motion event is `eventMonoS` (monotonic seconds) or `lastMotionAgeS` (seconds before
  `monoS`), either may be absent or null.
- `latch`: `null` or the `nextLatch` returned by the previous evaluation
  `{generation, eventMonoS, deadlineMonoS}`. Never persisted across boot.

## Semantics

1. Latch (`nextLatch`), with `holdS = rules.motion.holdS`; computed whether or not a rule uses it:
   - keep = `latch` if `latch.generation == presence.generation` and `latch.deadlineMonoS > monoS`, else null;
   - if `state` is `unknown`: return keep (unknown never creates or refreshes a latch; the event
     fields are ignored);
   - event E = `eventMonoS` if it is a finite number, else `monoS - lastMotionAgeS` if
     `lastMotionAgeS` is a finite number, else no event: return keep;
   - if E > `monoS` (a future event): return keep;
   - if keep and E <= `keep.eventMonoS + 1`: return keep (the same event polled again, within 1 s
     of jitter; repeated polls never extend the deadline);
   - if E + holdS <= `monoS`: return keep (too old to latch);
   - else return `{generation: presence.generation, eventMonoS: E, deadlineMonoS: E + holdS}`.
   The latch is active iff `nextLatch` is not null (deadline exclusive).
2. If `clockValid` is false: sleep and windows are inactive. Page = `motion.page` if it is set and
   the latch is active (`why: "motion"`), else `pages[0].id` (`why: "clock"`); `asleep: false`;
   `nextBoundary: null`.
3. A range `{start, end, days}` (minutes S and E, S != E) contains (day, minute) iff
   - S < E: `day` in days and S <= minute < E;
   - S > E (overnight, belongs to the day it starts): (`day` in days and minute >= S) or
     (`(day + 6) % 7` in days and minute < E) (Sunday's early hours belong to Saturday).
4. Window page W = the page of the first window in list order containing now, else none.
   Stable page = W, else `pages[0].id`.
5. Sleep: if `sleep.enabled` and the sleep range contains now, and not (`sleep.wakeOnMotion` and
   the latch is active): page = stable page, `asleep: true`, `why: "sleep"`.
6. Otherwise `asleep: false` and: `motion.page` if set and the latch is active (`why: "motion"`),
   else W (`why: "window"`), else `pages[0].id` (`why: "home"`). Woken from sleep follows the same
   precedence: motion page > window > Home.
   `motion.page` may be Home: then Home shows over W while the latch is active and `why` is
   `"motion"`, not `"home"` (`why: "home"` means no rule applied).
7. `nextBoundary`: wall-clock minutes from now to the next minute (1..10080 ahead) at which an
   enabled sleep range or any window starts or ends (a range's end belongs to the day after its
   start day when it crosses midnight); null if there are none or `clockValid` is false. Edges that
   would not change the result still count. Implementations set a timer for it (and for the latch
   deadline) and keep a periodic recovery timer; DST may make the real wait an hour off.

`why` is one of `sleep | motion | window | home | clock`.

## Files

| File | Covers |
|---|---|
| `sleep.json` | [start,end) endpoints, overnight day-of-start incl. Sunday wrap, disabled sleep, same-day sleep, asleep on a window page |
| `windows.json` | first window wins (both orders), overnight windows, gaps, no rules (null boundary) |
| `motion.json` | latch creation, single hold, jitter, new events, unknown, generation reset, absent, future/negative ages, no motion page, motion beats window |
| `wake.json` | wakeOnMotion precedence motion > window > Home, unknown keeping an earlier latch, back to sleep, wake off |
| `motion-home.json` | motion page Home: Home over a page time while held, back to the window after the hold, why motion (not home), wakeOnMotion wakes to Home, wake off, clock not credible |
| `clock.json` | clock not credible: Home, schedules inactive, motion still applies |
| `local-time.json` | DST skipped and repeated minutes (America/New_York 2026), wall-clock boundaries, zone changes |
