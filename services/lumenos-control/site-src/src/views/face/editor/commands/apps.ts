// App commands: placing an app from the palette, moving a placed app to another box or onto
// empty glass, and the "can it go here" rules (each app once a page; page and face limits).
import { boxName, boxPlace } from '../describe';
import { M, type Point } from '../model';
import { cloneDoc } from '../state/docKeys';
import { growToFit } from './geometry';
import { countApps, countBoxes, pageDoc, refuse, type EditTarget, type Outcome } from './outcome';

/** Where a new box goes when there is no drop point. */
const CENTRE: Point = { x: 540, y: 960 };

export interface AddCheck {
  ok: boolean;
  /** The app is already on this page (it drags to move instead). */
  placed?: boolean;
  why?: string;
}

/** An app's place on a page: box index and position in that box. */
export interface AppPlace {
  i: number;
  j: number;
}

/** Whether `app` can be placed on this page. */
export function canAdd({ doc, page, catalog }: EditTarget, app: string): AddCheck {
  const entry = catalog.apps[app]!;
  if (entry.slot) return { ok: false, why: 'System slot · always on the face' };
  const here = pageDoc(doc, page);
  if (entry.role !== 'guide' && M.placed(here).has(app)) {
    const holder = here.containers.find((box) => box.apps.some((a) => a.app === app))!;
    return {
      ok: false,
      placed: true,
      why: 'Placed in ' + boxName(holder, catalog) + ' · drag to move',
    };
  }
  if (M.placements(here) >= M.LIMITS.placements) {
    return { ok: false, why: '24 apps is the most a page holds' };
  }
  if (countApps(doc) >= M.LIMITS2.placements) {
    return { ok: false, why: '90 apps is the most all pages hold' };
  }
  return { ok: true };
}

/** Where `app` sits on the page, or i = -1. */
export function placeOf({ doc, page }: EditTarget, app: string): AppPlace {
  const boxes = doc.pages[page]!.containers;
  const i = boxes.findIndex((box) => box.apps.some((a) => a.app === app));
  return { i, j: i < 0 ? -1 : boxes[i]!.apps.findIndex((a) => a.app === app) };
}

/** Add `app` to box `target` (an ordinary box), or place it in a new box near `at`. */
export function addApp(
  target: EditTarget,
  app: string,
  at: Point | null,
  into: number = -1,
): Outcome {
  const { doc, page, catalog } = target;
  const check = canAdd(target, app);
  if (!check.ok) return refuse(check.why ?? '');
  const title = M.TITLES[app];
  const boxes = doc.pages[page]!.containers;
  const guide = catalog.apps[app]!.role === 'guide';
  const box = into >= 0 ? boxes[into] : undefined;
  if (box && !guide && M.kind(box, catalog) === 'ordinary') {
    if (box.apps.length >= M.LIMITS.apps) return refuse('A box holds at most six apps.');
    const next = cloneDoc(doc);
    next.pages[page]!.containers[into]!.apps.push({ app, opts: { ...M.OPT_DEFAULTS[app] } });
    growToFit(pageDoc(next, page), catalog, into);
    return {
      ok: true,
      doc: next,
      status: 'Added ' + title + ' to ' + box.id + '.',
      announce: 'Added ' + title + ' to ' + box.id,
      place: { selected: into },
    };
  }
  if (boxes.length >= M.LIMITS.containers) return refuse('A page holds at most 12 boxes.');
  if (countBoxes(doc) >= M.LIMITS2.containers) {
    return refuse('All pages together hold at most 60 boxes.');
  }
  const created = M.newContainer(pageDoc(doc, page), catalog, app, at || CENTRE);
  if (!created) return refuse('No free space for a new box. Make room first.');
  const next = cloneDoc(doc);
  next.pages[page]!.containers.push(created);
  return {
    ok: true,
    doc: next,
    status: 'Placed ' + title + ' in a new box, ' + created.id + '.',
    announce: 'Placed ' + boxPlace(created),
    place: { selected: next.pages[page]!.containers.length - 1 },
  };
}

/**
 * A placed app moves: onto another box (it joins the end), or onto empty glass (a new box near
 * `at`). A box it leaves empty goes. Slots and keep-clear zones overlay the glass, so a drop on
 * one lands on the glass under it.
 */
export function moveApp(
  { doc, page, catalog }: EditTarget,
  from: AppPlace,
  into: number,
  at: Point | null,
): Outcome {
  const boxes = doc.pages[page]!.containers;
  const source = boxes[from.i];
  const moving = source?.apps[from.j];
  if (!source || !moving) return null;
  const title = M.TITLES[moving.app] || moving.app;
  if (into === from.i) return null;
  let to = into;
  const onto = to >= 0 ? boxes[to] : undefined;
  if (onto && M.kind(onto, catalog) !== 'ordinary') {
    if (!at) return refuse(title + ' can’t go into a system slot or keep-clear zone.');
    to = -1;
  }
  const dest = to >= 0 ? boxes[to] : undefined;
  if (dest) {
    if (dest.apps.length >= M.LIMITS.apps) return refuse('A box holds at most six apps.');
    const next = cloneDoc(doc);
    const here = pageDoc(next, page);
    M.moveApp(here, catalog, from.i, from.j, to, dest.apps.length);
    const selected = here.containers.findIndex((box) => box.id === dest.id);
    growToFit(here, catalog, selected);
    return {
      ok: true,
      doc: next,
      status: 'Moved ' + title + ' to ' + dest.id + '.',
      announce: 'Moved ' + title + ' to ' + dest.id,
      place: { selected },
    };
  }
  const full = boxes.length >= M.LIMITS.containers || countBoxes(doc) >= M.LIMITS2.containers;
  if (source.apps.length > 1 && full) return refuse('No room for another box.');
  const next = cloneDoc(doc);
  const here = pageDoc(next, page);
  const created = M.moveToNew(here, catalog, from.i, from.j, at || CENTRE);
  if (!created) return refuse('No free space for a new box there. Make room first.');
  return {
    ok: true,
    doc: next,
    status: 'Moved ' + title + ' to a new box, ' + created.id + '.',
    announce: 'Moved ' + title + ' to ' + boxPlace(created),
    place: { selected: here.containers.indexOf(created) },
  };
}
