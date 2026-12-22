# Face document contract fixtures (schema 1 and schema 2)

**These bytes are the canonical cross-repo contract for the Mirror face editor.**
The core repo (this directory) is the source of truth. The UI repo keeps a
byte-identical copy under its own `tests/fixtures/face/` with a
`MANIFEST.sha256`. Any change goes here first; the UI copy is then recopied and
its manifest regenerated. Do not edit the copies.

Three validators code against these files and must agree exactly:
the server (`services/lumenos-control/server/face.py`), the owner-site editor
(`server/site/face-model.js`) and the renderer (`apps/face-layout.js`).

Source: `mirror-notes/face-editor-spec.md` section 3, as amended by section 15
(Riley's decisions, 2026-12-21).

## Files

| File | What it is |
|---|---|
| `face.schema.json` | JSON Schema (draft 2020-12) for the face document. Section 3.1 plus the `keep-clear` app. |
| `catalog.json` | App catalog: roles, slot flag, drop scale, provisional minimum sizes, presets, and the footer data-fit `ladder` (per-level forecast/tide heights, tide line wraps by width) the editor uses to predict the renderer's fit. Section 3.3 plus `keep-clear`. |
| `footer-fit.json` | Renderer footer fit measured in Chromium by the UI repo's `tests/face-footer-fit-browser.py` (`--write` regenerates it there; copy it here): the `ladder` (must equal `catalog.json` `ladder`) and, for 1042 forecast/tides boxes (stack and cycle, widths 960/600/400, heights from the catalog minimum to 460, every scale), the data-fit level, dropped apps and overflow. The editor (`face-model.js fit`) must predict every row. |
| `valid/default.json` | DEFAULT face = today's face, plus one keep-clear guide at the old face gap (x 470, y 60, w 222, h 380). |
| `valid/cycle-motion.json` | Example layout: cycling glance box, presence-faded brief, moved toasts, amber preset with tint. |
| `invalid/*.json` | Refusal vectors, one per file. |

## Invalid vector format

```json
{"base": "default", "patch": [<RFC 6902 ops: add | remove | replace only>], "expect": {"error": "<code>", "at": "<path>"}}
```

Load `valid/default.json`, apply `patch` in order, validate, and the result must
be exactly `expect`. Every vector is self-contained, including `too-large.json`
(adds a 16400-char `/theme/pad`) and `limit-containers.json` (appends six
otherwise-valid keep-clear containers, 13 in total).

The three `order-*.json` vectors pin the order *within* a phase, where the
validators have disagreed before: object keys are checked in the document's own
key order (an unknown key is reported where it sits, not first), and missing
required keys are reported only after every present key has been checked.
`order-document.json` (bad `x`, then an unknown `color` later in the object),
`order-missing-after-extra.json` (`id` removed and `color` added: `color` wins)
and `order-option-extra.json` (opts `{"x": 1}` on forecast: the unknown `x`
wins over the missing `days`).

`at` paths look like `containers[2].visibility.fadeInMs`, `theme.colors.ink`,
or `""` for the root. Indices are input array indices.

## Validation phases

Phases run in this order; within a phase the first violation in document order
wins (present keys in document order, then missing required keys). Codes and rules are section 3.2, with these section 15 changes:

1. size: canonical JSON (sorted keys, compact) over 16384 bytes, `face_too_large`, `at: ""`.
2. fields: schema shape, types, enums, patterns, int bounds, multipleOf; booleans and floats are never ints, `face_fields`. In this phase an app item is checked only for its shape (`{app: string, opts: object}`, exact keys). The `containers` count is checked in phase 6, so 13 containers give `face_limit`, not `face_fields`.
3. apps: `app` not in the catalog, `face_app_unknown`.
4. apps: opts do not match the app's opts schema, `face_option_invalid`.
5. ids: duplicate container id, `face_id_duplicate`.
6. limits: more than 12 containers or more than 24 app placements, `face_limit`, `at: "containers"`.
7. apps: a catalog app appears more than once, `face_app_duplicate`. **Apps with role `guide` (`keep-clear`) are exempt**: any number may be placed, within the container limit.
8. slots: `agent-main` and `toasts` each appear exactly once (missing, `at: "containers"`). A container holding a slot app **or a guide app** must hold only that app, have mode `stack`, `cycle: null` and `visibility.when: "always"`, otherwise `face_slot_invalid` (`at` = `.apps`, `.mode`, `.cycle` or `.visibility.when`).
9. rects: `x+w <= 1020` (`at` `.w`) and `y+h <= 1860` (`at` `.h`), `face_rect_invalid`.
10. rects: `agent-main` w >= 600, h >= 480; `toasts` w 480..960, h 120..480, `face_rect_invalid`.
11. **rects (new, section 15 D4)**: ordinary containers must not overlap. "Ordinary" means a container that holds neither a slot app nor a guide app. Two rects overlap when their interiors intersect (`a.x < b.x+b.w && b.x < a.x+a.w && a.y < b.y+b.h && b.y < a.y+a.h`; shared edges are fine). For each ordinary container in array order, if it overlaps any *earlier* ordinary container, refuse with `containers_overlap`, `at: "containers[j]"` (the later container). System slots and keep-clear guides may overlap anything.
12. fit: width below the largest catalog minW of the container's apps, `face_too_small`, `.w`.
13. fit: height below minH@1.5 (stack: the first app not dropped at 1.5; cycle: the max over all apps), `face_too_small`, `.h`.
14. timing: mode `cycle` needs non-null `cycle` (`.cycle`) and 2+ apps (`.apps`); mode `stack` needs `cycle: null` (`.cycle`), `face_timing`.
15. theme: `custom` preset needs colours, other presets need `colors: null`, `face_fields`, `theme.colors`.
16. theme: WCAG luminance ink >= 0.30, soft and accent >= 0.175, `face_contrast`.
17. theme: tint L × alphaPct/100 <= 0.004, `face_tint`, `theme.tint`.

## Keep-clear guides (section 15 D1)

The hard-coded face gap is gone. In its place is the catalog app `keep-clear`
(role `guide`, no options). It draws nothing on the glass; the editor shows it
hatched and labelled "Keep clear". A guide's minimum size is the schema minimum
(120 × 56), so the fit phases never refuse it.

A visible container that intersects a keep-clear zone is a **warning only**,
never a refusal. The server returns it in a `warnings[]` list; the proposed
entry shape is `{"warning": "keep_clear_crossed", "at": "containers[i]"}`.
For `valid/default.json` the expected warnings are exactly
`[{"warning": "keep_clear_crossed", "at": "containers[2]"}]` (the `now` box
crosses the guide by 60 px, as it crossed the old face gap). `cycle-motion.json`
has no guide and no warnings.

## Schema 2: pages, schedules and motion

Source: `mirror-notes/face-pages-spec.md`, section 8 (accepted amendments) over sections 1-7.
Schema 1 stays exactly as above and is accepted everywhere; it is normalized to schema 2.

| File | What it is |
|---|---|
| `face-pages.schema.json` | JSON Schema for schema 2: the schema-1 `$defs` plus `page`, `rules`, `time`, `days`. |
| `pages/valid/three-pages.json` | Home (today's default boxes), `morning` and `hello`; sleep 22:30-06:30 every day, `morning` 09:00-10:00 weekdays, motion page `hello`. The base of most vectors. |
| `pages/valid/motion-home.json` | `three-pages.json` with motion page `home` (allowed since 2026-12-22): Home comes back over a page time while someone is there. Same warnings as `three-pages.json`. |
| `pages/valid/limits.json` | Six pages, 60 containers and 90 placements (the totals), 12 windows, 24-code-point non-ASCII page names (astral too), Home renamed; canonical JSON 17711 bytes (over 16 KiB). |
| `pages/migrated/<name>.json` | The schema-2 normalization of every `valid/<name>.json` (one per schema-1 valid fixture). |
| `pages/invalid/*.json` | Refusal vectors, base `pages/valid/<base>.json`, same format as `invalid/`. |
| `rules/*.json` | Page-selection vectors; see `rules/README.md`. |

### Normalization

A schema-1 document `d` (validated by the schema-1 phases above) becomes exactly

```json
{"schema": 2, "canvas": d.canvas, "theme": d.theme,
 "pages": [{"id": "home", "name": "Home", "containers": d.containers}],
 "rules": {"sleep": {"enabled": false, "start": "22:30", "end": "06:30", "days": [0,1,2,3,4,5,6], "wakeOnMotion": false},
           "windows": [], "motion": {"page": null, "holdS": 60, "fadeInMs": 600, "fadeOutMs": 1500}}}
```

Dispatch: an object whose `schema` is the integer 1 takes the schema-1 phases; anything else takes
the schema-2 phases (so `"schema": 3` is `face_fields` at `schema`). A schema-1 refusal keeps its
schema-1 pointer (`containers[2].w`).

### Schema-2 validation phases

Same conventions as schema 1: phases in order, first violation in document order within a phase,
present keys in input order before missing required keys, booleans and floats are never ints.

1. size: canonical JSON over **49152** bytes, `face_too_large`, `at: ""`.
2. fields (`face_fields`): the shape of `face-pages.schema.json` except what later phases own:
   `pages` length, page `id` pattern, page `name` content, container count per page,
   `rules.windows` length, the `time` pattern and the `days` items. So in this phase a page is
   `{id: string, name: string, containers: array (2+ items, schema-1 container shape)}`, a time is a
   string, `days` is an array, `motion.page` is null or a string. Motion `holdS` 5-3600 and fades
   0-5000 in steps of 100 are int bounds here.
3. pages:
   1. no pages: `face_home_required`, `at: "pages"`;
   2. more than 6 pages: `face_limit`, `at: "pages"`;
   3. `pages[0].id` is not `"home"`: `face_home_required`, `pages[0].id`;
   4. for each page in order: id not `^[a-z][a-z0-9-]{0,23}$`, `face_page_invalid` `pages[i].id`;
      name invalid, `face_page_invalid` `pages[i].name`; id already used by an earlier page,
      `face_page_duplicate` `pages[i].id`.
   A valid name has 1-24 **code points** (not UTF-16 units), none of them U+0000-U+001F,
   U+007F-U+009F, U+2028, U+2029 or a surrogate U+D800-U+DFFF, and at least one that is not
   U+0020 SPACE.
4. containers, page-major: for each page in order, schema-1 phases 3-14 on its containers with
   every `at` prefixed `pages[i].` (`pages[1].containers[3].w`). App uniqueness and container ids
   are per page: the same app or container id may appear on other pages. The one change: a page
   missing `agent-main` or `toasts` is `face_page_slot_missing`, `at: "pages[i].containers"`
   (slot shape is still `face_slot_invalid`, checked first as in schema 1).
5. totals: more than **60** containers or more than **90** app placements across all pages,
   `face_limit`, `at: "pages"`.
6. theme: schema-1 phases 15-17 (`theme.*`).
7. rules (`face_rule_invalid`), in this order:
   1. sleep: `start`, then `end` (time `^([01][0-9]|2[0-3]):[0-5][0-9]$`); `end == start` at
      `.end`; then `days`. Disabled sleep is still checked (it keeps its times).
   2. windows: more than 12 at `rules.windows`; then each window in order: `page` must name a
      page other than `pages[0]` (`.page`), then `start`, `end`, `end == start` (`.end`), `days`.
   3. motion: a non-null `page` must name a page of this document, Home (`pages[0]`) included
      (`rules.motion.page`). Only windows exclude Home (amended 2026-12-22, spec 8.9).
   Days: an empty array at `.days`; otherwise each item in order must be an integer 0-6
   (0 = Sunday) not already listed, else `.days[k]`.

Raw documents with dangling references are refused here (`window-dangling-after-delete.json`,
`motion-dangling-after-delete.json`): an editor that deletes a page removes its windows and clears
`motion.page` in the same document before saving.

### Schema-2 warnings

`keep_clear_crossed` is computed per page with `at: "pages[i].containers[j]"`. In addition
`{"warning": "window_overlap", "at": "rules.windows[j]"}` for each window that matches some
(day, minute) an earlier window also matches (the earlier one wins). `three-pages.json` warns
exactly `[{"warning": "keep_clear_crossed", "at": "pages[0].containers[2]"}]`.

## Changing these files

Change them only through Track S. After any change, update the UI repo copy
and its `MANIFEST.sha256` in the same release step.
