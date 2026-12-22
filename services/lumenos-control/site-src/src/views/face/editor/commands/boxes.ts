// Box commands: keyboard nudges and resizes, and removing a box.
import { boxName, boxPlace } from '../describe';
import { M, type Rect } from '../model';
import { cloneDoc } from '../state/docKeys';
import { blockers, boundRect, SAFE_BOTTOM, SAFE_RIGHT, sizeLimits } from './geometry';
import { pageDoc, refuse, type EditTarget, type Outcome } from './outcome';

export const overlapReason = (ids: string[]) =>
  'Boxes can’t overlap: ' + ids.join(', ') + ' is in the way.';

export interface Nudge {
  /** -1, 0 or 1 on each axis. */
  dx: number;
  dy: number;
  /** A column instead of the 8 px rhythm. */
  wide: boolean;
  /** Resize instead of move. */
  resize: boolean;
}

/** Arrows move a box 8 px (Shift: a column); Alt resizes it. */
export function nudgeBox({ doc, page, catalog }: EditTarget, index: number, nudge: Nudge): Outcome {
  const box = doc.pages[page]!.containers[index];
  if (!box) return null;
  const step = nudge.wide ? M.COLUMN : M.RHYTHM;
  const start: Rect = { x: box.x, y: box.y, w: box.w, h: box.h };
  const limits = sizeLimits(box, catalog);
  const rect = nudge.resize
    ? {
        ...start,
        w: Math.max(limits.minW, Math.min(limits.maxW, start.w + nudge.dx * step)),
        h: Math.max(limits.minH, Math.min(limits.maxH, start.h + nudge.dy * step)),
      }
    : boundRect(box, catalog, {
        ...start,
        x: start.x + nudge.dx * step,
        y: start.y + nudge.dy * step,
      });
  if (rect.x + rect.w > SAFE_RIGHT || rect.y + rect.h > SAFE_BOTTOM) {
    return refuse('That would cross the safe margin.');
  }
  const hits = blockers(pageDoc(doc, page), catalog, index, rect);
  if (hits.length) return refuse(overlapReason(hits));
  const next = cloneDoc(doc);
  const moved = Object.assign(next.pages[page]!.containers[index]!, rect);
  return { ok: true, doc: next, announce: boxPlace(moved) };
}

/** Set one of a box's position and size fields, unless that would overlap another box. */
export function setBoxRect(
  { doc, page, catalog }: EditTarget,
  index: number,
  field: keyof Rect,
  value: number,
): Outcome {
  const box = doc.pages[page]!.containers[index];
  if (!box) return null;
  const rect = { x: box.x, y: box.y, w: box.w, h: box.h, [field]: value };
  const hits = blockers(pageDoc(doc, page), catalog, index, rect);
  if (hits.length) return refuse(overlapReason(hits));
  const next = cloneDoc(doc);
  const changed = next.pages[page]!.containers[index]!;
  changed[field] = value;
  return { ok: true, doc: next, announce: boxPlace(changed) };
}

/** Remove a box (system slots stay). */
export function removeBox({ doc, page, catalog }: EditTarget, index: number): Outcome {
  const box = doc.pages[page]!.containers[index];
  if (!box) return null;
  if (M.kind(box, catalog) === 'slot') {
    const title = M.TITLES[M.slotApp(box, catalog) ?? ''] ?? '';
    return refuse('The ' + title.toLowerCase() + ' is a system slot. Move or resize it instead.');
  }
  const next = cloneDoc(doc);
  next.pages[page]!.containers.splice(index, 1);
  return {
    ok: true,
    doc: next,
    status: 'Removed ' + boxName(box, catalog) + '. Undo brings it back.',
    announce: 'Removed ' + box.id,
    place: { selected: -1 },
  };
}
