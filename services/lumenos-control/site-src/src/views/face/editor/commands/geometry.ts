// Box geometry on the 1080x1920 canvas: size limits, the no-overlap rule, sliding up to a
// neighbour, resizing from a handle and paint order. Pure functions over one page.
import { M, type Catalog, type Container, type PageDoc, type Rect } from '../model';

/** The safe margin's far edges (the canvas is 1080x1920 with a 60 px margin). */
export const SAFE_RIGHT = 1020;
export const SAFE_BOTTOM = 1860;
const SAFE_LEFT = 60;
const SAFE_TOP = 60;

export interface SizeLimits {
  minW: number;
  minH: number;
  maxW: number;
  maxH: number;
}

/** Min and max sizes of a box: slot rects, guide limits, else what its apps need at 1.5. */
export function sizeLimits(container: Container, catalog: Catalog): SizeLimits {
  const slotRect = M.SLOT_RECT[M.slotApp(container, catalog) ?? ''];
  if (slotRect) {
    return { minW: slotRect.w[0], minH: slotRect.h[0], maxW: slotRect.w[1], maxH: slotRect.h[1] };
  }
  if (M.kind(container, catalog) === 'guide') {
    return { minW: M.LIMITS.minW, minH: M.LIMITS.minH, maxW: 960, maxH: 1800 };
  }
  let neededH: number;
  if (container.mode === 'cycle') {
    neededH = Math.max(...container.apps.map((app) => M.minH(app, catalog, 1.5)));
  } else {
    // A stack needs room for its first app that is still shown at the largest text size.
    const first = container.apps.find((app) => {
      const dropAt = catalog.apps[app.app]!.dropAtScale;
      return !(dropAt !== null && dropAt <= 1.5);
    });
    neededH = first ? M.minH(first, catalog, 1.5) : 0;
  }
  return {
    minW: Math.max(M.LIMITS.minW, ...container.apps.map((app) => M.minW(app, catalog))),
    minH: Math.max(M.LIMITS.minH, neededH),
    maxW: 960,
    maxH: 1800,
  };
}

/** `rect` kept inside the safe margin and the box's size limits. */
export function boundRect(container: Container, catalog: Catalog, rect: Rect): Rect {
  const limits = sizeLimits(container, catalog);
  const sized = { ...rect, w: Math.min(rect.w, limits.maxW), h: Math.min(rect.h, limits.maxH) };
  return M.clampRect(sized, { w: limits.minW, h: limits.minH });
}

/** Ids of the ordinary boxes `rect` would overlap if box `index` moved there. */
export function blockers(page: PageDoc, catalog: Catalog, index: number, rect: Rect): string[] {
  return M.overlapping(page, catalog, index, rect);
}

/** Slide from `from` toward `to`, axis by axis, stopping where the box would touch another. */
export function slideClear(
  page: PageDoc,
  catalog: Catalog,
  index: number,
  from: Rect,
  to: Rect,
): Rect {
  let rect = { ...from };
  for (const axis of ['x', 'y'] as const) {
    const step = Math.sign(to[axis] - rect[axis]);
    while (rect[axis] !== to[axis]) {
      const next = { ...rect, [axis]: rect[axis] + step };
      if (blockers(page, catalog, index, next).length) break;
      rect = next;
    }
  }
  return rect;
}

/** `start` resized by (dx, dy) from the handle on `edges` (e.g. "nw"). */
export function resizeRect(start: Rect, dx: number, dy: number, edges: string): Rect {
  const rect = { ...start };
  if (edges.includes('e')) rect.w = Math.round(start.w + dx);
  if (edges.includes('s')) rect.h = Math.round(start.h + dy);
  if (edges.includes('w')) {
    rect.x = Math.round(start.x + dx);
    rect.w = start.w - (rect.x - start.x);
  }
  if (edges.includes('n')) {
    rect.y = Math.round(start.y + dy);
    rect.h = start.h - (rect.y - start.y);
  }
  return rect;
}

/** A resize kept inside the box's limits and the safe margin; the opposite edges stay put. */
export function clampResize(
  container: Container,
  catalog: Catalog,
  start: Rect,
  rect: Rect,
  edges: string,
): Rect {
  const limits = sizeLimits(container, catalog);
  const out = { ...rect };
  if (edges.includes('w')) {
    const right = start.x + start.w;
    out.w = Math.max(limits.minW, Math.min(limits.maxW, right - Math.max(SAFE_LEFT, out.x)));
    out.x = right - out.w;
  } else {
    out.w = Math.max(limits.minW, Math.min(limits.maxW, out.w, SAFE_RIGHT - out.x));
  }
  if (edges.includes('n')) {
    const bottom = start.y + start.h;
    out.h = Math.max(limits.minH, Math.min(limits.maxH, bottom - Math.max(SAFE_TOP, out.y)));
    out.y = bottom - out.h;
  } else {
    out.h = Math.max(limits.minH, Math.min(limits.maxH, out.h, SAFE_BOTTOM - out.y));
  }
  return out;
}

/** The order boxes paint in: by layer, then top to bottom. */
export function paintOrder(containers: readonly Container[]): number[] {
  return containers
    .map((_, index) => index)
    .sort((a, b) => {
      const first = containers[a]!;
      const second = containers[b]!;
      return first.z - second.z || first.y - second.y || a - b;
    });
}

/**
 * A box that gained an app grows downward (then upward) to the height its apps need at the
 * largest text size, if the glass has room; otherwise it stays and the too-small check says so.
 * Edits `page` in place (a clone).
 */
export function growToFit(page: PageDoc, catalog: Catalog, index: number): void {
  const box = page.containers[index];
  if (!box || M.kind(box, catalog) !== 'ordinary') return;
  const limits = sizeLimits(box, catalog);
  const w = Math.max(box.w, limits.minW);
  const h = Math.max(box.h, limits.minH);
  if (w === box.w && h === box.h) return;
  const tops = [box.y, Math.max(SAFE_TOP, box.y + box.h - h)];
  const lefts = [
    box.x,
    Math.max(SAFE_LEFT, Math.min(box.x, SAFE_RIGHT - w)),
    Math.max(SAFE_LEFT, box.x + box.w - w),
  ];
  for (const y of tops) {
    for (const x of lefts) {
      const rect = { x, y, w, h };
      const inside = x + w <= SAFE_RIGHT && y + h <= SAFE_BOTTOM;
      if (inside && !blockers(page, catalog, index, rect).length) {
        Object.assign(box, rect);
        return;
      }
    }
  }
}
