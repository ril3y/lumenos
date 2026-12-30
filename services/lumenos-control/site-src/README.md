# Owner site (React)

Source of the LumenOS owner settings site. `npm run build` writes `index.html`, `app.js` and
`app.css` into `../server/site/`, plus `owner.css` (the static agent guide's styles, copied from
`src/styles/owner.css`, their one source). That output is committed so the image build needs no
Node. `scripts/check-owner-site-build.sh` (and `tests/test_owner_site_build.py`) rebuild it with the
pinned lockfile (running `npm ci` when `node_modules` is missing or from another lockfile) and
fail when it is stale.

```sh
npm ci            # exact versions from package-lock.json
npm run check     # typecheck + lint + format:check + build
npm run format    # prettier --write
LUMENOS_CONTROL_URL=https://127.0.0.1:8443 npm run dev   # proxy a local synthetic server only
```

Layout:

- `src/api/` – `api()` fetch client (CSRF, error codes) and shared reply types.
- `src/session/`, `src/status/`, `src/password/` – providers for the session, the `#status`
  toast and the one shared password `<dialog>`.
- `src/hooks/` – shared hooks (`useSession`, `useStatus`, `usePassword`, `useOnShow`, …).
- `src/components/` – shared UI (`Icon`, `Chip`, `Segmented`, `Fact`, and the tiles world's
  primitives `ViewTitle` and `Tile` / `ActionTile`).
- `src/shell/` – sign-in form, nav (the rail on laptops; the bottom bar and its More sheet on
  phones), hash routes and `ViewSection`. `routes.ts` maps the eight nav sections and their
  sub-tabs (`#schedule/motion`, `#system/ssh`, `#mirror/edit`) to views, and the old one-view
  hashes (`#display`, `#ssh`, …) to their new homes.
- `src/views/<id>/` – one folder per view, registered in `src/views/registry.ts`.
- `src/views/face/editor/` – the face editor shared by Face, Schedules and Motion:
  `state/` (pure reducers for the draft with its undo history, and for the server state),
  `commands/` (pure edit commands that refuse or return the next document), `server/` (load,
  save, conflict, preview, 401 retry), `sim/` (the simulator and the cycle timer, in their own
  contexts so a cycle tick redraws only the artboard) and `fields/`. Documents are never
  edited in place: commands clone the draft before calling the shared face-model mutators.
- `src/styles/` – the site CSS, imported once from `main.tsx`: `owner.css` (tokens, type and
  shared controls; also the agent guide's stylesheet), `primitives.css`, `shell.css`, `views.css`
  and one file per larger view.
- `build/` – build-time helpers: the bundled code's license notices (prepended to `app.js`
  after minification) and the `owner.css` copy for the agent guide.

Shared modules stay at their served paths and are imported through the `@site` alias:
`@site/face-model.js` (byte-for-byte shared with the renderer and server; never edit or
reformat it here) and `@site/qrcode.js` (vendored; its MIT notice stays in the file and is
copied into the notices at the top of `app.js`, with React's).

The server's CSP allows no inline script or style: never use `dangerouslySetInnerHTML`; set
dynamic geometry with React `style` props (CSSOM), not style attributes in static HTML.
