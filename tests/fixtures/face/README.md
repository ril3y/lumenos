# Face document contract fixtures (schema 1)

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

## Changing these files

Change them only through Track S. After any change, update the UI repo copy
and its `MANIFEST.sha256` in the same release step.
