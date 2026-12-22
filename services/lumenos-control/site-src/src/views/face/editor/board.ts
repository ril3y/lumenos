// Artboard editing: pointer drag (move, handles resize; snap unless Alt; ordinary boxes never
// overlap), keyboard nudges, and placing, moving and removing apps and boxes.
import type { DragEvent, KeyboardEvent, PointerEvent } from 'react';
import type { FaceEditor } from './FaceEditor';
import { M, type Container, type Guides, type Point, type Rect } from './model';

/** Min and max sizes of a box: slot rects, guide limits, else what its apps need at 1.5. */
export function mins(ed: FaceEditor, c: Container) {
  const k = ed.kind(c);
  const r = M.SLOT_RECT[M.slotApp(c, ed.catalog) ?? ''];
  if (r) return { w: r.w[0], h: r.h[0], W: r.w[1], H: r.h[1] };
  if (k === 'guide') return { w: M.LIMITS.minW, h: M.LIMITS.minH, W: 960, H: 1800 };
  const cat = (app: string) => ed.catalog.apps[app]!;
  let need: number;
  if (c.mode === 'cycle') need = Math.max(...c.apps.map((a) => M.minH(a, ed.catalog, 1.5)));
  else {
    const first = c.apps.find((a) => {
      const d = cat(a.app).dropAtScale;
      return !(d !== null && d <= 1.5);
    });
    need = first ? M.minH(first, ed.catalog, 1.5) : 0;
  }
  return {
    w: Math.max(M.LIMITS.minW, ...c.apps.map((a) => M.minW(a, ed.catalog))),
    h: Math.max(M.LIMITS.minH, need),
    W: 960,
    H: 1800,
  };
}

function bound(ed: FaceEditor, c: Container, r: Rect): Rect {
  const m = mins(ed, c);
  return M.clampRect({ ...r, w: Math.min(r.w, m.W), h: Math.min(r.h, m.H) }, m);
}

/** Ids of the ordinary boxes `r` would overlap if box `i` moved there. */
export function blocked(ed: FaceEditor, i: number, r: Rect): string[] {
  return M.overlapping(ed.pageDoc(), ed.catalog, i, r);
}

/** Slide from `from` toward `to`, axis by axis, stopping where the box would touch another. */
function slide(ed: FaceEditor, i: number, from: Rect, to: Rect): Rect {
  let r = { ...from };
  for (const ax of ['x', 'y'] as const) {
    const d = Math.sign(to[ax] - r[ax]);
    while (r[ax] !== to[ax]) {
      const n = { ...r, [ax]: r[ax] + d };
      if (blocked(ed, i, n).length) break;
      r = n;
    }
  }
  return r;
}

/**
 * System slots paint above the boxes, so a pointer on an unselected slot goes to the box under
 * it, if any; a selected slot keeps the pointer so it can be dragged across boxes.
 */
export function hit(target: EventTarget | null, x: number, y: number): HTMLElement | null {
  const b = target instanceof Element ? target.closest<HTMLElement>('.fe-box') : null;
  if (!b || b.dataset.kind !== 'slot' || b.getAttribute('aria-pressed') === 'true') return b;
  const under = document
    .elementsFromPoint(x, y)
    .map((n) => n.closest<HTMLElement>('.fe-box'))
    .find((n) => n && n.dataset.kind !== 'slot');
  return under || b;
}

const indexOf = (ed: FaceEditor, id: string | undefined) => ed.cs().findIndex((c) => c.id === id);
const point = (ed: FaceEditor, e: { clientX: number; clientY: number }): Point => ({
  x: e.clientX / ed.s,
  y: e.clientY / ed.s,
});

/** The order boxes paint in: by layer, then top to bottom. */
export function paintOrder(ed: FaceEditor): number[] {
  const cs = ed.cs();
  return cs.map((_, i) => i).sort((a, z) => cs[a]!.z - cs[z]!.z || cs[a]!.y - cs[z]!.y || a - z);
}

export function pointerDown(ed: FaceEditor, e: PointerEvent<HTMLElement>): void {
  if (e.button > 0) return;
  const b = hit(e.target, e.clientX, e.clientY);
  if (!b) {
    if (e.target instanceof Element && e.target.closest('.fe-board')) ed.select(-1);
    return;
  }
  const i = indexOf(ed, b.dataset.id);
  const c = ed.box(i);
  if (!c) return;
  const edge = (b.contains(e.target as Node) && (e.target as HTMLElement).dataset.edge) || '';
  const rect = { x: c.x, y: c.y, w: c.w, h: c.h };
  ed.drag = {
    i,
    id: c.id,
    el: b,
    edge,
    p: point(ed, e),
    rect,
    last: { ...rect },
    moved: false,
    warned: false,
    blocked: false,
    order: paintOrder(ed),
  };
  b.setPointerCapture(e.pointerId);
  e.preventDefault();
  b.focus({ preventScroll: true });
  if (i !== ed.sel) ed.select(i);
}

function resizeTo(r0: Rect, dx: number, dy: number, E: string): Rect {
  const cand = { ...r0 };
  if (E.includes('e')) cand.w = Math.round(r0.w + dx);
  if (E.includes('s')) cand.h = Math.round(r0.h + dy);
  if (E.includes('w')) {
    cand.x = Math.round(r0.x + dx);
    cand.w = r0.w - (cand.x - r0.x);
  }
  if (E.includes('n')) {
    cand.y = Math.round(r0.y + dy);
    cand.h = r0.h - (cand.y - r0.y);
  }
  return cand;
}

function clampResize(ed: FaceEditor, c: Container, r0: Rect, cand: Rect, E: string): Rect {
  const m = mins(ed, c);
  const out = { ...cand };
  if (E.includes('w')) {
    const right = r0.x + r0.w;
    out.w = Math.max(m.w, Math.min(m.W, right - Math.max(60, out.x)));
    out.x = right - out.w;
  } else out.w = Math.max(m.w, Math.min(m.W, out.w, 1020 - out.x));
  if (E.includes('n')) {
    const bottom = r0.y + r0.h;
    out.h = Math.max(m.h, Math.min(m.H, bottom - Math.max(60, out.y)));
    out.y = bottom - out.h;
  } else out.h = Math.max(m.h, Math.min(m.H, out.h, 1860 - out.y));
  return out;
}

export function pointerMove(ed: FaceEditor, e: PointerEvent<HTMLElement>): void {
  const d = ed.drag;
  if (!d) return;
  const p = point(ed, e);
  const dx = p.x - d.p.x;
  const dy = p.y - d.p.y;
  if (!d.moved && Math.abs(dx) + Math.abs(dy) < 3 / ed.s) return;
  d.moved = true;
  const c = ed.box(d.i);
  if (!c) return;
  const r0 = d.rect;
  const targets = M.snapTargets(ed.pageDoc(), d.i);
  let cand: Rect;
  let guides: Guides = { x: [], y: [] };
  if (!d.edge) {
    cand = { ...r0, x: Math.round(r0.x + dx), y: Math.round(r0.y + dy) };
    if (!e.altKey) ({ rect: cand, guides } = M.snapMove(cand, targets));
    cand = bound(ed, c, cand);
  } else {
    cand = resizeTo(r0, dx, dy, d.edge);
    if (!e.altKey) ({ rect: cand, guides } = M.snapResize(cand, d.edge, targets));
    cand = clampResize(ed, c, r0, cand, d.edge);
  }
  const hits = blocked(ed, d.i, cand);
  d.blocked = hits.length > 0;
  if (hits.length) {
    cand = d.edge ? d.last : slide(ed, d.i, d.last, cand);
    if (!d.warned) {
      d.warned = true;
      ed.status('Boxes can’t overlap: ' + hits.join(', ') + ' is in the way.');
    }
  }
  d.last = cand;
  Object.assign(c, cand);
  ed.guides = hits.length ? { x: [], y: [] } : guides;
  ed.redraw(false);
}

export function pointerUp(ed: FaceEditor): void {
  const d = ed.drag;
  if (!d) return;
  ed.drag = null;
  ed.guides = { x: [], y: [] };
  const c = ed.box(d.i);
  if (d.moved && c) ed.commit(ed.where(c));
  else ed.redraw(false);
}

const ARROWS: Record<string, [number, number]> = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, -1],
  ArrowDown: [0, 1],
};

/** Keys on a focused box: arrows move 8 px, Shift a column, Alt resizes; Delete removes. */
export function boxKey(ed: FaceEditor, e: KeyboardEvent<HTMLElement>): void {
  const b = e.target instanceof Element ? e.target.closest<HTMLElement>('.fe-box') : null;
  if (!b) return;
  const i = indexOf(ed, b.dataset.id);
  const c = ed.box(i);
  if (!c) return;
  if (e.key === 'Escape') {
    ed.select(-1);
    return;
  }
  if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault();
    ed.tab = 'inspect';
    ed.focusAt = ed.pa() + 'containers[' + i + '].x';
    ed.select(i);
    return;
  }
  if (e.key === 'Delete' || e.key === 'Backspace') {
    e.preventDefault();
    remove(ed, i);
    return;
  }
  const dir = ARROWS[e.key];
  if (!dir) return;
  e.preventDefault();
  if (i !== ed.sel) ed.select(i);
  const step = e.shiftKey ? M.COLUMN : M.RHYTHM;
  const r0 = { x: c.x, y: c.y, w: c.w, h: c.h };
  const m = mins(ed, c);
  const r = e.altKey
    ? {
        ...r0,
        w: Math.max(m.w, Math.min(m.W, r0.w + dir[0] * step)),
        h: Math.max(m.h, Math.min(m.H, r0.h + dir[1] * step)),
      }
    : bound(ed, c, { ...r0, x: r0.x + dir[0] * step, y: r0.y + dir[1] * step });
  if (r.x + r.w > 1020 || r.y + r.h > 1860) {
    ed.status('That would cross the safe margin.', 'error');
    return;
  }
  const hits = blocked(ed, i, r);
  if (hits.length) {
    ed.status('Boxes can’t overlap: ' + hits.join(', ') + ' is in the way.', 'error');
    return;
  }
  Object.assign(c, r);
  ed.commit(ed.where(c));
}

/** Remove a box (system slots stay). */
export function remove(ed: FaceEditor, i: number): void {
  const c = ed.box(i);
  if (!c) return;
  if (ed.kind(c) === 'slot') {
    const title = M.TITLES[M.slotApp(c, ed.catalog) ?? ''] ?? '';
    ed.status(
      'The ' + title.toLowerCase() + ' is a system slot. Move or resize it instead.',
      'error',
    );
    return;
  }
  ed.cs().splice(i, 1);
  ed.sel = -1;
  ed.status('Removed ' + ed.nameOf(c) + '. Undo brings it back.');
  ed.commit('Removed ' + c.id);
}

export interface CanAdd {
  ok: boolean;
  placed?: boolean;
  why?: string;
}

/** Whether `app` can be placed on this page (each app once a page; page and face limits). */
export function canAdd(ed: FaceEditor, app: string): CanAdd {
  const c = ed.catalog.apps[app]!;
  if (c.slot) return { ok: false, why: 'System slot · always on the face' };
  if (c.role !== 'guide' && M.placed(ed.pageDoc()).has(app)) {
    const holder = ed.cs().find((x) => x.apps.some((a) => a.app === app))!;
    return { ok: false, placed: true, why: 'Placed in ' + ed.nameOf(holder) + ' · drag to move' };
  }
  if (M.placements(ed.pageDoc()) >= M.LIMITS.placements)
    return { ok: false, why: '24 apps is the most a page holds' };
  if (ed.appsAll() >= M.LIMITS2.placements)
    return { ok: false, why: '90 apps is the most all pages hold' };
  return { ok: true };
}

/** Add `app` to box `target`, or place it in a new box near `at`. */
export function addApp(ed: FaceEditor, app: string, at: Point | null, target?: number): void {
  const ok = canAdd(ed, app);
  if (!ok.ok) {
    ed.status(ok.why ?? '', 'error');
    return;
  }
  const title = M.TITLES[app];
  const guide = ed.catalog.apps[app]!.role === 'guide';
  const into = target !== undefined && target >= 0 ? ed.box(target) : undefined;
  if (into && target !== undefined && !guide && ed.kind(into) === 'ordinary') {
    if (into.apps.length >= M.LIMITS.apps) {
      ed.status('A box holds at most six apps.', 'error');
      return;
    }
    into.apps.push({ app, opts: { ...M.OPT_DEFAULTS[app] } });
    ed.sel = target;
    grow(ed, target);
    ed.status('Added ' + title + ' to ' + into.id + '.');
    ed.commit('Added ' + title + ' to ' + into.id);
    return;
  }
  if (ed.cs().length >= M.LIMITS.containers || ed.boxesAll() >= M.LIMITS2.containers) {
    ed.status(
      ed.cs().length >= M.LIMITS.containers
        ? 'A page holds at most 12 boxes.'
        : 'All pages together hold at most 60 boxes.',
      'error',
    );
    return;
  }
  const c = M.newContainer(ed.pageDoc(), ed.catalog, app, at || { x: 540, y: 960 });
  if (!c) {
    ed.status('No free space for a new box. Make room first.', 'error');
    return;
  }
  ed.cs().push(c);
  ed.sel = ed.cs().length - 1;
  ed.status('Placed ' + title + ' in a new box, ' + c.id + '.');
  ed.commit('Placed ' + ed.where(c));
}

/**
 * A box that gained an app grows downward (then upward) to the height its apps need at the
 * largest text size, if the glass has room; otherwise it stays and the too-small check says so.
 */
export function grow(ed: FaceEditor, i: number): void {
  const c = ed.box(i);
  if (!c || ed.kind(c) !== 'ordinary') return;
  const m = mins(ed, c);
  const w = Math.max(c.w, m.w);
  const hh = Math.max(c.h, m.h);
  if (w === c.w && hh === c.h) return;
  for (const y of [c.y, Math.max(60, c.y + c.h - hh)]) {
    for (const x of [c.x, Math.max(60, Math.min(c.x, 1020 - w)), Math.max(60, c.x + c.w - w)]) {
      const r = { x, y, w, h: hh };
      if (r.x + r.w <= 1020 && r.y + r.h <= 1860 && !blocked(ed, i, r).length) {
        Object.assign(c, r);
        return;
      }
    }
  }
}

/**
 * A placed app moves: onto another box (joins its end), or onto empty glass (a new box). A box
 * it leaves empty goes.
 */
export function moveApp(
  ed: FaceEditor,
  from: { i: number; j: number },
  target: number,
  at: Point | null,
): void {
  const c = ed.box(from.i);
  const a = c && c.apps[from.j];
  if (!c || !a) return;
  const title = M.TITLES[a.app] || a.app;
  let to = target;
  if (to === from.i) return;
  const dest = to >= 0 ? ed.box(to) : undefined;
  if (dest && ed.kind(dest) !== 'ordinary') {
    // Slots and guides overlay the glass: a drop there lands on the glass under them.
    if (!at) {
      ed.status(title + ' can’t go into a system slot or keep-clear zone.', 'error');
      return;
    }
    to = -1;
  }
  const t = to >= 0 ? ed.box(to) : undefined;
  if (t) {
    if (t.apps.length >= M.LIMITS.apps) {
      ed.status('A box holds at most six apps.', 'error');
      return;
    }
    const id = t.id;
    M.moveApp(ed.pageDoc(), ed.catalog, from.i, from.j, to, t.apps.length);
    ed.sel = ed.cs().findIndex((x) => x.id === id);
    grow(ed, ed.sel);
    ed.status('Moved ' + title + ' to ' + id + '.');
    ed.commit('Moved ' + title + ' to ' + id);
    return;
  }
  if (
    c.apps.length > 1 &&
    (ed.cs().length >= M.LIMITS.containers || ed.boxesAll() >= M.LIMITS2.containers)
  ) {
    ed.status('No room for another box.', 'error');
    return;
  }
  const n = M.moveToNew(ed.pageDoc(), ed.catalog, from.i, from.j, at || { x: 540, y: 960 });
  if (!n) {
    ed.status('No free space for a new box there. Make room first.', 'error');
    return;
  }
  ed.sel = ed.cs().indexOf(n);
  ed.status('Moved ' + title + ' to a new box, ' + n.id + '.');
  ed.commit('Moved ' + title + ' to ' + ed.where(n));
}

/** The board accepts a drag that carries an app. */
export function dragOver(ed: FaceEditor, e: DragEvent<HTMLElement>): void {
  if (!ed.dragApp) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = ed.dragApp.from ? 'move' : 'copy';
}

/** Drop onto a box or empty glass. */
export function drop(ed: FaceEditor, e: DragEvent<HTMLElement>, board: HTMLElement): void {
  const d = ed.dragApp;
  ed.dragApp = null;
  if (!d) return;
  e.preventDefault();
  const r = board.getBoundingClientRect();
  const p = { x: (e.clientX - r.left) / ed.s, y: (e.clientY - r.top) / ed.s };
  const b = hit(e.target, e.clientX, e.clientY);
  const to = b ? indexOf(ed, b.dataset.id) : -1;
  if (d.from) moveApp(ed, d.from, to, p);
  else addApp(ed, d.app, p, to);
}
