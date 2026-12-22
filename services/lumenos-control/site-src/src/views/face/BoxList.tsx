// With no box selected: how to edit, and every box on the page as a button.
import { useFaceEditor } from './editor/useFaceEditor';
import { M } from './editor/model';

export function BoxList() {
  const editor = useFaceEditor();
  const pick = (j: number, id: string) => {
    editor.select(j);
    document.querySelector<HTMLElement>(`.fe-board .fe-box[data-id="${CSS.escape(id)}"]`)?.focus();
  };
  return (
    <>
      <p className="fe-help">
        Select a box on the face to edit it. Tab moves between boxes; arrows nudge 8 px,
        Shift+arrows a column, Alt+arrows resize; Delete removes; Ctrl+Z undoes.
      </p>
      <ul className="fe-list">
        {editor.cs().map((x, j) => {
          const k = editor.kind(x);
          const what =
            k === 'slot'
              ? 'System slot'
              : k === 'guide'
                ? 'Guide'
                : x.apps.map((a) => M.TITLES[a.app]).join(', ');
          return (
            <li key={x.id}>
              <button type="button" className="fe-row" onClick={() => pick(j, x.id)}>
                <b>{editor.nameOf(x)}</b>
                <small>{what}</small>
              </button>
            </li>
          );
        })}
      </ul>
    </>
  );
}
