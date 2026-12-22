// With no box selected: how to edit, and every box on the page as a button.
import { M } from './editor/model';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';

export function BoxList() {
  const { boxes, kindOf, nameOf } = useLoadedEditor();
  const { select, focus } = useEditorActions();
  const pick = (index: number, id: string) => {
    select(index);
    focus('box:' + id);
  };
  return (
    <>
      <p className="fe-help">
        Select a box on the face to edit it. Tab moves between boxes; arrows nudge 8 px,
        Shift+arrows a column, Alt+arrows resize; Delete removes; Ctrl+Z undoes.
      </p>
      <ul className="fe-list">
        {boxes.map((box, index) => {
          const kind = kindOf(box);
          const what =
            kind === 'slot'
              ? 'System slot'
              : kind === 'guide'
                ? 'Guide'
                : box.apps.map((app) => M.TITLES[app.app]).join(', ');
          return (
            <li key={box.id}>
              <button type="button" className="fe-row" onClick={() => pick(index, box.id)}>
                <b>{nameOf(box)}</b>
                <small>{what}</small>
              </button>
            </li>
          );
        })}
      </ul>
    </>
  );
}
