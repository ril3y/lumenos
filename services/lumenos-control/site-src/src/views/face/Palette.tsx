// The Widgets tab: every catalog app. Click adds to the selected box or places a new one; drag
// drops onto a box or empty glass. A placed app drags to move; slots select.
import { addApp, canAdd, placeOf } from './editor/commands/apps';
import { M } from './editor/model';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';

export function Palette() {
  const { doc, pageIndex, selected, boxes, catalog, kindOf } = useLoadedEditor();
  const actions = useEditorActions();
  const current = boxes[selected];
  const into = current && kindOf(current) === 'ordinary' ? selected : -1;
  const target = { doc, page: pageIndex, selected, catalog };
  const help =
    (into >= 0
      ? `Click to add to ${current!.id}, or drag onto the face.`
      : 'Click to place in a new box, or drag onto the face.') +
    ' Each app is placed once a page; drag a placed one to move it.';

  /** A slot or a placed app selects its box instead of adding. */
  const selectHolder = (app: string, slot: boolean) => {
    const index = slot
      ? boxes.findIndex((box) => M.slotApp(box, catalog) === app)
      : placeOf(target, app).i;
    actions.select(index);
    actions.setTab('inspect');
  };

  return (
    <>
      <p className="fe-help">{help}</p>
      <ul className="fe-palette">
        {Object.keys(catalog.apps).map((app) => {
          const check = canAdd(target, app);
          const entry = catalog.apps[app]!;
          const blurb = check.ok
            ? M.BLURBS[app]
            : entry.slot
              ? M.BLURBS[app] + ' Select to move it.'
              : check.why;
          return (
            <li key={app}>
              <button
                type="button"
                className="fe-pal"
                data-app={app}
                data-placed={check.placed ? 'true' : undefined}
                draggable={check.ok || !!check.placed}
                aria-disabled={!check.ok && !entry.slot && !check.placed ? 'true' : 'false'}
                onDragStart={(event) => {
                  actions.startAppDrag(
                    check.placed ? { app, from: placeOf(target, app) } : { app },
                  );
                  event.dataTransfer.setData('text/plain', app);
                  event.dataTransfer.effectAllowed = check.placed ? 'move' : 'copy';
                }}
                onDragEnd={actions.endAppDrag}
                onClick={() => {
                  if (entry.slot || check.placed) return selectHolder(app, entry.slot);
                  const guide = entry.role === 'guide';
                  actions.apply(addApp(actions.target(), app, null, guide ? -1 : into));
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
