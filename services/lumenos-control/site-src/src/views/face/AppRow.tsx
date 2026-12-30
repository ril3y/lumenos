// One app in the selected box: reorder (buttons, Alt+Up/Down, drag), remove, options, and
// "Move to" another box. The row also drags onto the face to move the app there.
import { Icon } from '../../components/Icon';
import { useState, type DragEvent, type KeyboardEvent } from 'react';
import { AppOptions } from './AppOptions';
import { moveApp } from './editor/commands/apps';
import { boxPath } from './editor/commands/outcome';
import { M } from './editor/model';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';
import { useField } from './editor/useField';

interface Props {
  /** The box (index on the page). */
  index: number;
  /** The app's position in the box. */
  position: number;
}

export function AppRow({ index, position }: Props) {
  const { boxes, pageIndex, kindOf } = useLoadedEditor();
  const actions = useEditorActions();
  const [dragging, setDragging] = useState(false);
  const box = boxes[index]!;
  const app = box.apps[position]!;
  const title = M.TITLES[app.app] || app.app;
  const appAt = (at: number) => boxPath(pageIndex, index, `.apps[${at}].app`);
  const row = useField(appAt(position));
  const others = boxes
    .map((other, k) => [other, k] as const)
    .filter(([other, k]) => k !== index && kindOf(other) === 'ordinary');

  /** Swap with the neighbour `step` away. */
  const reorder = (step: -1 | 1) => {
    const to = position + step;
    if (to < 0 || to >= box.apps.length) return;
    actions.editBox(
      index,
      (edited) => {
        M.reorderApp(edited, position, step);
      },
      { announce: M.TITLES[app.app] + ' moved to position ' + (to + 1), focus: appAt(to) },
    );
  };

  const onKeyDown = (event: KeyboardEvent<HTMLLIElement>) => {
    if (!event.altKey || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return;
    event.preventDefault();
    reorder(event.key === 'ArrowUp' ? -1 : 1);
  };

  const onDragStart = (event: DragEvent<HTMLLIElement>) => {
    if (event.target !== event.currentTarget) return;
    actions.startAppDrag({ app: app.app, from: { i: index, j: position } });
    event.dataTransfer.setData('text/plain', app.app);
    event.dataTransfer.effectAllowed = 'move';
    setDragging(true);
  };

  const fromThisBox = () => {
    const drag = actions.appDrag();
    return drag?.from && drag.from.i === index ? drag.from : null;
  };

  const onDragOver = (event: DragEvent<HTMLLIElement>) => {
    if (!fromThisBox()) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
  };

  /** Another row of this box dropped here takes this position. */
  const onDrop = (event: DragEvent<HTMLLIElement>) => {
    const from = fromThisBox();
    if (!from) return;
    event.preventDefault();
    event.stopPropagation();
    actions.endAppDrag();
    if (from.j === position) return;
    const moved = box.apps[from.j];
    actions.editBox(
      index,
      (edited) => {
        const [item] = edited.apps.splice(from.j, 1);
        if (item) edited.apps.splice(position, 0, item);
      },
      {
        announce: M.TITLES[moved?.app ?? ''] + ' moved to position ' + (position + 1),
        focus: appAt(position),
      },
    );
  };

  const removeApp = () =>
    actions.editBox(index, (edited) => {
      edited.apps.splice(position, 1);
      if (edited.mode === 'cycle' && edited.apps.length < 2) {
        edited.mode = 'stack';
        edited.cycle = null;
      }
    });

  const label =
    title +
    ', position ' +
    (position + 1) +
    ' of ' +
    box.apps.length +
    '. Alt+Up or Alt+Down reorders; drag onto the face to move.';

  return (
    <li
      {...row}
      tabIndex={0}
      draggable
      className={dragging ? 'fe-app-row dragging' : 'fe-app-row'}
      aria-label={label}
      onKeyDown={onKeyDown}
      onDragStart={onDragStart}
      onDragEnd={() => {
        actions.endAppDrag();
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
            className="ghost fe-step fe-step-up"
            aria-label={'Move ' + M.TITLES[app.app] + ' up'}
            disabled={position === 0}
            onClick={() => reorder(-1)}
          >
            <Icon name="back" />
          </button>
          <button
            type="button"
            className="ghost fe-step fe-step-down"
            aria-label={'Move ' + M.TITLES[app.app] + ' down'}
            disabled={position === box.apps.length - 1}
            onClick={() => reorder(1)}
          >
            <Icon name="back" />
          </button>
          <button
            type="button"
            className="ghost"
            aria-label={'Remove ' + M.TITLES[app.app]}
            disabled={box.apps.length < 2}
            onClick={removeApp}
          >
            Remove
          </button>
        </span>
      </div>
      <AppOptions index={index} position={position} />
      <label className="fe-field" htmlFor={`fe-move-${position}`}>
        <span>Move to</span>
        <select
          id={`fe-move-${position}`}
          value=""
          onChange={(event) => {
            const choice = event.target.value;
            if (choice === '') return;
            const into = choice === 'new' ? -1 : Number(choice);
            actions.apply(moveApp(actions.target(), { i: index, j: position }, into, null));
          }}
        >
          <option value="">{'Keep in ' + box.id}</option>
          {others.map(([other, k]) => (
            <option key={other.id} value={String(k)} disabled={other.apps.length >= M.LIMITS.apps}>
              {other.id}
            </option>
          ))}
          <option value="new">A new box</option>
        </select>
      </label>
    </li>
  );
}
