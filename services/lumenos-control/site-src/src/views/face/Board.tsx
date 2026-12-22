// The simulated 1080x1920 artboard under one scale: guides, boxes, agent overlays. Boxes drag
// (move), their handles resize, apps drop onto it from the palette and the inspector.
import { useEffect, useLayoutEffect, useRef, type CSSProperties } from 'react';
import { BoardBox } from './BoardBox';
import { AgentOverlay } from './AgentOverlay';
import { BoardGuides } from './BoardGuides';
import {
  boxKey,
  dragOver,
  drop,
  paintOrder,
  pointerDown,
  pointerMove,
  pointerUp,
} from './editor/board';
import { M } from './editor/model';
import { pathOf } from './editor/messages';
import type { FaceEditor } from './editor/FaceEditor';
import { useFaceEditor } from './editor/useFaceEditor';

const LABEL =
  'Mirror face, 1080 by 1920. Tab to a box; arrows move it, Shift moves a column, Alt resizes.';

/** Fit the artboard to its column (and to the window height on a desktop). */
function fit(editor: FaceEditor, wrap: HTMLElement): void {
  const phone = matchMedia('(max-width: 760px)').matches;
  const w = wrap.clientWidth;
  const hh = phone ? innerHeight * 0.7 : Math.max(420, innerHeight - 120);
  editor.setBoardScale(Math.max(0.12, Math.min(w / 1080, hh / 1920)));
}

export function Board() {
  const editor = useFaceEditor();
  const wrap = useRef<HTMLDivElement>(null);
  const board = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    if (wrap.current) fit(editor, wrap.current);
  });

  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const onResize = () => fit(editor, el);
    const observer = new ResizeObserver(onResize);
    observer.observe(el);
    window.addEventListener('resize', onResize);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', onResize);
    };
  }, [editor]);

  const t = editor.doc.theme;
  const colors = t.colors || editor.catalog.presets[t.preset] || M.SCENE;
  const vars = {
    '--ink': colors.ink,
    '--soft': colors.soft,
    '--accent': colors.accent,
    '--cw': t.clockWeight,
    '--ts': editor.scale,
    '--tint-c': t.tint ? t.tint.color : '#000000',
    '--tint-a': t.tint ? t.tint.alphaPct / 100 : 0,
  } as CSSProperties;

  const warn = new Set(
    editor.warn
      .filter((w) => w.warning === 'keep_clear_crossed' && pathOf(w.at)?.p === editor.page)
      .map((w) => pathOf(w.at)!.i),
  );
  const bad = pathOf(editor.invalidAt());
  const badId = bad && bad.p === editor.page ? editor.box(bad.i)?.id : undefined;
  const order = editor.drag ? editor.drag.order : paintOrder(editor);
  const cs = editor.cs();

  return (
    <div className="fe-stagewrap" ref={wrap}>
      <div className="fe-frame" style={{ '--preview-scale': editor.s.toFixed(4) } as CSSProperties}>
        <div
          ref={board}
          className={editor.awake ? 'fe-board' : 'fe-board asleep'}
          role="application"
          tabIndex={-1}
          aria-label={LABEL}
          data-overlay={editor.overlay}
          style={vars}
          onPointerDown={(e) => pointerDown(editor, e)}
          onPointerMove={(e) => pointerMove(editor, e)}
          onPointerUp={() => pointerUp(editor)}
          onPointerCancel={() => pointerUp(editor)}
          onKeyDown={(e) => boxKey(editor, e)}
          onDragOver={(e) => dragOver(editor, e)}
          onDrop={(e) => {
            if (board.current) drop(editor, e, board.current);
          }}
        >
          <BoardGuides />
          {order.map((i) => {
            const c = cs[i];
            if (!c) return null;
            return (
              <BoardBox key={c.id} c={c} index={i} warn={warn.has(i)} invalid={badId === c.id} />
            );
          })}
          <AgentOverlay />
          <div className="fe-guides">
            {editor.guides.x.map((x, k) => (
              <i key={'x' + k} className="gx" style={{ '--x': x } as CSSProperties} />
            ))}
            {editor.guides.y.map((y, k) => (
              <i key={'y' + k} className="gy" style={{ '--y': y } as CSSProperties} />
            ))}
          </div>
        </div>
      </div>
      <p className="fe-caption">Approximate. Preview shows it on the Mirror for two minutes.</p>
    </div>
  );
}
