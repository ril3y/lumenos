// The Widgets tab: every catalog app. Click adds to the selected box or places a new one; drag
// drops onto a box or empty glass. A placed app drags to move; slots select.
import { addApp, canAdd } from './editor/board';
import { M } from './editor/model';
import { useFaceEditor } from './editor/useFaceEditor';

export function Palette() {
  const editor = useFaceEditor();
  const sel = editor.box(editor.sel);
  const target = sel && editor.kind(sel) === 'ordinary' ? editor.sel : -1;
  const help =
    (target >= 0
      ? `Click to add to ${sel!.id}, or drag onto the face.`
      : 'Click to place in a new box, or drag onto the face.') +
    ' Each app is placed once a page; drag a placed one to move it.';

  /** Where `app` sits on this page. */
  const placedAt = (app: string) => {
    const i = editor.cs().findIndex((c) => c.apps.some((a) => a.app === app));
    return { i, j: i < 0 ? -1 : editor.box(i)!.apps.findIndex((a) => a.app === app) };
  };

  return (
    <>
      <p className="fe-help">{help}</p>
      <ul className="fe-palette">
        {Object.keys(editor.catalog.apps).map((app) => {
          const ok = canAdd(editor, app);
          const entry = editor.catalog.apps[app]!;
          const guide = entry.role === 'guide';
          const slot = entry.slot;
          const blurb = ok.ok
            ? M.BLURBS[app]
            : slot
              ? M.BLURBS[app] + ' Select to move it.'
              : ok.why;
          return (
            <li key={app}>
              <button
                type="button"
                className="fe-pal"
                data-app={app}
                data-placed={ok.placed ? 'true' : undefined}
                draggable={ok.ok || !!ok.placed}
                aria-disabled={String(!ok.ok && !slot && !ok.placed) as 'true' | 'false'}
                onDragStart={(e) => {
                  editor.startAppDrag(ok.placed ? { app, from: placedAt(app) } : { app });
                  e.dataTransfer.setData('text/plain', app);
                  e.dataTransfer.effectAllowed = ok.placed ? 'move' : 'copy';
                }}
                onDragEnd={() => editor.endAppDrag()}
                onClick={() => {
                  if (slot || ok.placed) {
                    const j = slot
                      ? editor.cs().findIndex((c) => M.slotApp(c, editor.catalog) === app)
                      : placedAt(app).i;
                    editor.select(j);
                    editor.setTab('inspect');
                    return;
                  }
                  addApp(editor, app, null, guide ? -1 : target);
                }}
              >
                <b>{M.TITLES[app] || app}</b>
                <small>{blurb}</small>
              </button>
            </li>
          );
        })}
      </ul>
    </>
  );
}
