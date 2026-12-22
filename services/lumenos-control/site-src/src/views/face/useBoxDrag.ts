// Dragging boxes on the artboard: the box moves, its handles resize it; edges snap to the
// columns and other boxes unless Alt is held; ordinary boxes never overlap (a move slides up to
// the box in the way). Each frame is drawn without committing; the drop commits once.
import { useRef, useState, type PointerEvent } from 'react';
import { boxUnderPointer } from './boardHit';
import { overlapReason } from './editor/commands/boxes';
import {
  blockers,
  boundRect,
  clampResize,
  paintOrder,
  resizeRect,
  slideClear,
} from './editor/commands/geometry';
import { pageDoc } from './editor/commands/outcome';
import { boxPlace } from './editor/describe';
import { M, type Guides, type Point, type Rect } from './editor/model';
import { cloneDoc } from './editor/state/docKeys';
import { useEditorActions } from './editor/useFaceEditor';

const NO_GUIDES: Guides = { x: [], y: [] };

/** Pointer bookkeeping for one drag (not drawn). */
interface Gesture {
  index: number;
  /** '' for a move, else the handle's edges, e.g. 'nw'. */
  edge: string;
  start: Point;
  rect: Rect;
  last: Rect;
  moved: boolean;
  warned: boolean;
}

/** What the artboard draws while a box is dragged. */
export interface DragView {
  id: string;
  /** Another box is in the way. */
  blocked: boolean;
  /** Paint order frozen for the drag, so the captured element never moves in the DOM. */
  order: number[];
}

export function useBoxDrag(boardScale: number) {
  const actions = useEditorActions();
  const gesture = useRef<Gesture | null>(null);
  const [view, setView] = useState<DragView | null>(null);
  const [guides, setGuides] = useState<Guides>(NO_GUIDES);

  const toCanvas = (event: { clientX: number; clientY: number }): Point => ({
    x: event.clientX / boardScale,
    y: event.clientY / boardScale,
  });

  const onPointerDown = (event: PointerEvent<HTMLElement>) => {
    if (event.button > 0) return;
    const hit = boxUnderPointer(event.target, event.clientX, event.clientY);
    if (!hit) {
      actions.select(-1);
      return;
    }
    const { doc, page, selected } = actions.target();
    const boxes = doc.pages[page]!.containers;
    const index = boxes.findIndex((box) => box.id === hit.id);
    const box = boxes[index];
    if (!box) return;
    const rect = { x: box.x, y: box.y, w: box.w, h: box.h };
    gesture.current = {
      index,
      edge: hit.edge,
      start: toCanvas(event),
      rect,
      last: { ...rect },
      moved: false,
      warned: false,
    };
    hit.element.setPointerCapture(event.pointerId);
    event.preventDefault();
    hit.element.focus({ preventScroll: true });
    setView({ id: box.id, blocked: false, order: paintOrder(boxes) });
    if (index !== selected) actions.select(index);
  };

  const onPointerMove = (event: PointerEvent<HTMLElement>) => {
    const drag = gesture.current;
    if (!drag) return;
    const point = toCanvas(event);
    const dx = point.x - drag.start.x;
    const dy = point.y - drag.start.y;
    if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 3 / boardScale) return;
    drag.moved = true;
    const { doc, page, catalog } = actions.target();
    const box = doc.pages[page]!.containers[drag.index];
    if (!box) return;
    const here = pageDoc(doc, page);
    const targets = M.snapTargets(here, drag.index);
    const snap = !event.altKey;
    let rect: Rect;
    let snapped = NO_GUIDES;
    if (!drag.edge) {
      rect = { ...drag.rect, x: Math.round(drag.rect.x + dx), y: Math.round(drag.rect.y + dy) };
      if (snap) ({ rect, guides: snapped } = M.snapMove(rect, targets));
      rect = boundRect(box, catalog, rect);
    } else {
      rect = resizeRect(drag.rect, dx, dy, drag.edge);
      if (snap) ({ rect, guides: snapped } = M.snapResize(rect, drag.edge, targets));
      rect = clampResize(box, catalog, drag.rect, rect, drag.edge);
    }
    const hits = blockers(here, catalog, drag.index, rect);
    if (hits.length) {
      rect = drag.edge ? drag.last : slideClear(here, catalog, drag.index, drag.last, rect);
      if (!drag.warned) {
        drag.warned = true;
        actions.status(overlapReason(hits));
      }
    }
    drag.last = rect;
    const next = cloneDoc(doc);
    Object.assign(next.pages[page]!.containers[drag.index]!, rect);
    actions.drag(next);
    setGuides(hits.length ? NO_GUIDES : snapped);
    setView((current) => current && { ...current, blocked: hits.length > 0 });
  };

  const onPointerUp = () => {
    const drag = gesture.current;
    if (!drag) return;
    gesture.current = null;
    setGuides(NO_GUIDES);
    setView(null);
    const { doc, page } = actions.target();
    const box = doc.pages[page]!.containers[drag.index];
    if (drag.moved && box) actions.endDrag(boxPlace(box));
  };

  return { view, guides, onPointerDown, onPointerMove, onPointerUp };
}
