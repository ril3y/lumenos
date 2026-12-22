// One app in the selected box: reorder (buttons, Alt+Up/Down, drag), remove, options, and
// "Move to" another box. The row also drags onto the face to move the app there.
import { useState, type DragEvent, type KeyboardEvent } from 'react';
import { AppOptions } from './AppOptions';
import { moveApp } from './editor/board';
import { M } from './editor/model';
import { useFaceEditor } from './editor/useFaceEditor';

interface Props {
  index: number;
  j: number;
}

export function AppRow({ index: i, j }: Props) {
  const editor = useFaceEditor();
  const [dragging, setDragging] = useState(false);
  const c = editor.box(i)!;
  const a = c.apps[j]!;
  const title = M.TITLES[a.app] || a.app;
  const AT = editor.pa() + `containers[${i}].apps[${j}]`;
  const others = editor
    .cs()
    .map((x, k) => [x, k] as const)
    .filter(([x, k]) => k !== i && editor.kind(x) === 'ordinary');

  /** Swap with the neighbour `d` away; focus follows the app. */
  const reorder = (d: number) => {
    if (j + d < 0 || j + d >= c.apps.length) return;
    editor.editBox(
      i,
      (box) => {
        M.reorderApp(box, j, d);
        editor.focusField(editor.pa() + `containers[${i}].apps[${j + d}].app`);
      },
      M.TITLES[a.app] + ' moved to position ' + (j + d + 1),
    );
  };

  const onKey = (e: KeyboardEvent<HTMLLIElement>) => {
    if (!e.altKey || !['ArrowUp', 'ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    reorder(e.key === 'ArrowUp' ? -1 : 1);
  };

  const onDragStart = (e: DragEvent<HTMLLIElement>) => {
    if (e.target !== e.currentTarget) return;
    editor.startAppDrag({ app: a.app, from: { i, j } });
    e.dataTransfer.setData('text/plain', a.app);
    e.dataTransfer.effectAllowed = 'move';
    setDragging(true);
  };

  const onDragOver = (e: DragEvent<HTMLLIElement>) => {
    const d = editor.dragApp;
    if (d && d.from && d.from.i === i) {
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
    }
  };

  /** Drop another row of this box here: it takes this position. */
  const onDrop = (e: DragEvent<HTMLLIElement>) => {
    const d = editor.dragApp;
    if (!d || !d.from || d.from.i !== i) return;
    e.preventDefault();
    e.stopPropagation();
    editor.endAppDrag();
    const from = d.from.j;
    if (from === j) return;
    const moved = c.apps[from];
    editor.editBox(
      i,
      (box) => {
        const [x] = box.apps.splice(from, 1);
        if (x) box.apps.splice(j, 0, x);
        editor.focusField(editor.pa() + `containers[${i}].apps[${j}].app`);
      },
      M.TITLES[moved?.app ?? ''] + ' moved to position ' + (j + 1),
    );
  };

  const removeApp = () =>
    editor.editBox(i, (box) => {
      box.apps.splice(j, 1);
      if (box.mode === 'cycle' && box.apps.length < 2) {
        box.mode = 'stack';
        box.cycle = null;
      }
    });

  const label =
    title +
    ', position ' +
    (j + 1) +
    ' of ' +
    c.apps.length +
    '. Alt+Up or Alt+Down reorders; drag onto the face to move.';

  return (
    <li
      data-at={AT + '.app'}
      aria-invalid={editor.invalid(AT + '.app')}
      tabIndex={0}
      draggable
      className={dragging ? 'fe-app-row dragging' : 'fe-app-row'}
      aria-label={label}
      onKeyDown={onKey}
      onDragStart={onDragStart}
      onDragEnd={() => {
        editor.endAppDrag();
        setDragging(false);
      }}
      onDragOver={onDragOver}
      onDrop={onDrop}
    >
      <div className="fe-app-head">
        <b>{title}</b>
        <span className="fe-app-tools">
          <button
            type="button"
            className="ghost"
            aria-label={'Move ' + M.TITLES[a.app] + ' up'}
            disabled={j === 0}
            onClick={() => reorder(-1)}
          >
            ↑
          </button>
          <button
            type="button"
            className="ghost"
            aria-label={'Move ' + M.TITLES[a.app] + ' down'}
            disabled={j === c.apps.length - 1}
            onClick={() => reorder(1)}
          >
            ↓
          </button>
          <button
            type="button"
            className="ghost"
            aria-label={'Remove ' + M.TITLES[a.app]}
            disabled={c.apps.length < 2}
            onClick={removeApp}
          >
            Remove
          </button>
        </span>
      </div>
      <AppOptions index={i} j={j} />
      <label className="fe-field" htmlFor={`fe-move-${j}`}>
        <span>Move to</span>
        <select
          id={`fe-move-${j}`}
          value=""
          onChange={(e) => {
            const v = e.target.value;
            if (v === '') return;
            moveApp(editor, { i, j }, v === 'new' ? -1 : Number(v), null);
          }}
        >
          <option value="">{'Keep in ' + c.id}</option>
          {others.map(([x, k]) => (
            <option key={x.id} value={String(k)} disabled={x.apps.length >= M.LIMITS.apps}>
              {x.id}
            </option>
          ))}
          <option value="new">A new box</option>
        </select>
      </label>
    </li>
  );
}
