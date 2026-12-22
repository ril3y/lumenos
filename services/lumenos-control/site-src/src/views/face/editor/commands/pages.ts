// Page commands: Home | … | + Add page. Ids are stable; renaming changes only the name. Home
// stays first and can't be deleted or moved.
import { ERR } from '../messages';
import { M } from '../model';
import { cloneDoc } from '../state/docKeys';
import { countApps, countBoxes, refuse, type EditTarget, type Outcome } from './outcome';

/** Focus keys of the page tools' move buttons. */
export const MOVE_PAGE_FOCUS = { left: 'move-page-left', right: 'move-page-right' } as const;

/** The `at` of a page's tab (focus goes there when the page changes). */
export const pageTabAt = (page: number) => 'pages[' + page + '].id';

/** Add a blank page called `name`, or (name === null) duplicate the page being edited. */
export function addPage({ doc, page, catalog }: EditTarget, name: string | null): Outcome {
  const source = doc.pages[page]!;
  const duplicate = name === null;
  const boxes = duplicate ? source.containers.length : 2;
  const apps = duplicate ? source.containers.reduce((n, box) => n + box.apps.length, 0) : 2;
  if (
    countBoxes(doc) + boxes > M.LIMITS2.containers ||
    countApps(doc) + apps > M.LIMITS2.placements
  ) {
    return refuse('All pages together hold at most 60 boxes and 90 apps. Remove some first.');
  }
  const next = cloneDoc(doc);
  let added;
  if (duplicate) added = M.duplicatePage(next, page);
  else {
    const trimmed = M.trimName(name);
    if (!M.pageName(trimmed)) return refuse('Name the page first: ' + ERR.face_page_invalid);
    added = M.addPage(next, catalog, trimmed);
  }
  if (!added) return refuse('Six pages is the most a face holds.');
  const index = next.pages.length - 1;
  return {
    ok: true,
    doc: next,
    status:
      (duplicate ? 'Duplicated ' + source.name + ' as ' : 'Added ') +
      added.name +
      '. Give it a time in Schedules or the motion rule in Motion.',
    announce: (duplicate ? 'Duplicated ' : 'Added ') + added.name,
    place: { page: index, selected: -1, addMenuOpen: false },
    focus: pageTabAt(index),
  };
}

/** Rename the page being edited; a refused name puts the old one back. */
export function renamePage({ doc, page }: EditTarget, value: string): Outcome {
  const current = doc.pages[page]!;
  const name = M.trimName(value);
  if (!M.pageName(name)) return refuse(ERR.face_page_invalid!);
  if (name === current.name) return null;
  const next = cloneDoc(doc);
  next.pages[page]!.name = name;
  return { ok: true, doc: next, announce: 'Renamed ' + current.name + ' to ' + name };
}

/** Move the page being edited one place left (-1) or right (1); focus stays on that button. */
export function movePage({ doc, page }: EditTarget, step: -1 | 1): Outcome {
  const next = cloneDoc(doc);
  if (!M.movePage(next, page, step)) return null;
  const side = step < 0 ? 'left' : 'right';
  return {
    ok: true,
    doc: next,
    announce: 'Moved ' + next.pages[page + step]!.name + ' ' + side,
    place: { page: page + step },
    focus: MOVE_PAGE_FOCUS[side],
  };
}

/** Delete the page being edited, with its page times and the motion rule that showed it. */
export function deletePage({ doc, page }: EditTarget): Outcome {
  const gone = doc.pages[page]!;
  const times = doc.rules.windows.filter((window) => window.page === gone.id).length;
  const motion = doc.rules.motion.page === gone.id;
  const next = cloneDoc(doc);
  if (!M.removePage(next, page)) return null;
  return {
    ok: true,
    doc: next,
    status:
      'Deleted ' +
      gone.name +
      (times ? ', its ' + times + ' page time' + (times > 1 ? 's' : '') : '') +
      (motion ? (times ? ' and' : ',') + ' the motion rule' : '') +
      '. Undo brings it back.',
    announce: 'Deleted ' + gone.name,
    place: { page: Math.max(0, page - 1), selected: -1 },
  };
}
