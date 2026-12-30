// The simulated 1080x1920 artboard under one scale: guides, boxes, agent overlays. Boxes drag
// (move), their handles resize, apps drop onto it from the palette and the inspector. Read-only,
// it only draws (the Mirror page's live view): no guides, no editing, nothing to focus.
import { useRef, type CSSProperties, type DragEvent, type KeyboardEvent } from 'react';
import type { ShowingMessage } from '../../api/types';
import { AgentOverlay } from './AgentOverlay';
import { BoardBox } from './BoardBox';
import { BoardGuides } from './BoardGuides';
import { boxUnderPointer } from './boardHit';
import { addApp, moveApp } from './editor/commands/apps';
import { nudgeBox, removeBox } from './editor/commands/boxes';
import { paintOrder } from './editor/commands/geometry';
import { pageDoc } from './editor/commands/outcome';
import { pathOf } from './editor/messages';
import { M } from './editor/model';
import { isShown } from './editor/sim/simulator';
import { useEditorActions, useLoadedEditor, useSimulator } from './editor/useFaceEditor';
import { useBoardScale } from './useBoardScale';
import { useBoxDrag } from './useBoxDrag';

const LABEL =
  'Mirror face, 1080 by 1920. Tab to a box; arrows move it, Shift moves a column, Alt resizes.';

const ARROWS: Record<string, readonly [number, number]> = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, -1],
  ArrowDown: [0, 1],
};

interface Props {
  /** Draw only, fitted to its box (the Mirror page's live view). */
  readOnly?: boolean;
  /** The accessible name when read-only. */
  label?: string;
  /** Agent messages on the Mirror now (titles only), drawn instead of the sample overlays. */
  messages?: readonly ShowingMessage[] | undefined;
}

export function Board({ readOnly = false, label, messages }: Props) {
  const editor = useLoadedEditor();
  const actions = useEditorActions();
  const simulator = useSimulator();
  const wrap = useRef<HTMLDivElement>(null);
  const boardScale = useBoardScale(wrap, readOnly ? 'box' : 'window');
  const drag = useBoxDrag(boardScale);
  const { doc, pageIndex, boxes, catalog } = editor;

  /** Keys on a focused box: arrows move 8 px, Shift a column, Alt resizes; Delete removes. */
  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    const box =
      event.target instanceof Element ? event.target.closest<HTMLElement>('.fe-box') : null;
    const index = boxes.findIndex((candidate) => candidate.id === box?.dataset.id);
    if (index < 0) return;
    if (event.key === 'Escape') return actions.select(-1);
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      return actions.inspectBox(index);
    }
    if (event.key === 'Delete' || event.key === 'Backspace') {
      event.preventDefault();
      return actions.apply(removeBox(actions.target(), index));
    }
    const arrow = ARROWS[event.key];
    if (!arrow) return;
    event.preventDefault();
    if (index !== editor.selected) actions.select(index);
    const [dx, dy] = arrow;
    actions.apply(
      nudgeBox(actions.target(), index, { dx, dy, wide: event.shiftKey, resize: event.altKey }),
    );
  };

  /** The board accepts a drag that carries an app. */
  const onDragOver = (event: DragEvent<HTMLElement>) => {
    const app = actions.appDrag();
    if (!app) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = app.from ? 'move' : 'copy';
  };

  /** An app dropped onto a box joins it; onto empty glass it gets a new box. */
  const onDrop = (event: DragEvent<HTMLElement>) => {
    const app = actions.appDrag();
    actions.endAppDrag();
    if (!app) return;
    event.preventDefault();
    const bounds = event.currentTarget.getBoundingClientRect();
    const at = {
      x: (event.clientX - bounds.left) / boardScale,
      y: (event.clientY - bounds.top) / boardScale,
    };
    const hit = boxUnderPointer(event.target, event.clientX, event.clientY);
    const into = hit ? boxes.findIndex((candidate) => candidate.id === hit.id) : -1;
    const target = actions.target();
    actions.apply(
      app.from ? moveApp(target, app.from, into, at) : addApp(target, app.app, at, into),
    );
  };

  const theme = doc.theme;
  const colors = theme.colors || catalog.presets[theme.preset] || M.SCENE;
  const vars = {
    '--ink': colors.ink,
    '--soft': colors.soft,
    '--accent': colors.accent,
    '--cw': theme.clockWeight,
    '--ts': simulator.scale,
    '--tint-c': theme.tint ? theme.tint.color : '#000000',
    '--tint-a': theme.tint ? theme.tint.alphaPct / 100 : 0,
  } as CSSProperties;

  const crossing = new Set(
    editor.warnings
      .filter((note) => note.warning === 'keep_clear_crossed' && pathOf(note.at)?.p === pageIndex)
      .map((note) => pathOf(note.at)!.i),
  );
  const bad = pathOf(editor.invalidAt);
  const badId = bad && bad.p === pageIndex ? boxes[bad.i]?.id : undefined;
  const order = drag.view ? drag.view.order : paintOrder(boxes);
  const here = pageDoc(doc, pageIndex);
  const editing = readOnly
    ? { role: 'img', 'aria-label': label }
    : {
        role: 'application',
        tabIndex: -1,
        'aria-label': LABEL,
        onPointerDown: drag.onPointerDown,
        onPointerMove: drag.onPointerMove,
        onPointerUp: drag.onPointerUp,
        onPointerCancel: drag.onPointerUp,
        onKeyDown,
        onDragOver,
        onDrop,
      };

  return (
    <div className={readOnly ? 'fe-stagewrap fe-readonly' : 'fe-stagewrap'} ref={wrap}>
      <div
        className="fe-frame"
        style={{ '--preview-scale': boardScale.toFixed(4) } as CSSProperties}
      >
        <div
          className={simulator.awake ? 'fe-board' : 'fe-board asleep'}
          data-overlay={simulator.overlay}
          style={vars}
          {...editing}
        >
          <BoardGuides />
          {order.map((index) => {
            const box = boxes[index];
            if (!box) return null;
            return (
              <BoardBox
                key={box.id}
                box={box}
                selected={index === editor.selected}
                shown={isShown(box, here, catalog, simulator)}
                crossesKeepClear={crossing.has(index)}
                invalid={badId === box.id}
                blocked={drag.view?.id === box.id && drag.view.blocked}
                readOnly={readOnly}
              />
            );
          })}
          <AgentOverlay messages={messages} />
          <div className="fe-guides">
            {drag.guides.x.map((x, k) => (
              <i key={'x' + k} className="gx" style={{ '--x': x } as CSSProperties} />
            ))}
            {drag.guides.y.map((y, k) => (
              <i key={'y' + k} className="gy" style={{ '--y': y } as CSSProperties} />
            ))}
          </div>
        </div>
      </div>
      {readOnly ? null : (
        <p className="fe-caption">Approximate. Preview shows it on the Mirror for two minutes.</p>
      )}
    </div>
  );
}
