// Pages: Home | … | + Add page. Ids are stable; renaming changes only the name. Home stays first
// and can't be deleted or moved.
import type { FaceEditor } from './FaceEditor';
import { ERR } from './messages';
import { M } from './model';

/** Switch the page being edited. */
export function setPage(ed: FaceEditor, i: number): void {
  if (i === ed.page || !ed.doc.pages[i]) return;
  ed.page = i;
  ed.sel = -1;
  ed.cyc = {};
  ed.vis = {};
  ed.addMenu = false;
  ed.announce('Editing ' + ed.pg().name);
  ed.focusAfterDraw('#fe-page-' + i);
  ed.render();
}

export function toggleAddMenu(ed: FaceEditor): void {
  ed.addMenu = !ed.addMenu;
  if (ed.addMenu) ed.focusAfterDraw('#fe-newpage', true);
  ed.redraw();
}

export function closeAddMenu(ed: FaceEditor): void {
  ed.addMenu = false;
  ed.redraw();
}

/** Add a blank page (named from the add menu) or duplicate the page being edited. */
export function addPage(ed: FaceEditor, dup: boolean): void {
  const input = document.getElementById('fe-newpage');
  const src = ed.pg();
  const need = dup ? src.containers.length : 2;
  const apps = dup ? src.containers.reduce((n, c) => n + c.apps.length, 0) : 2;
  if (ed.boxesAll() + need > M.LIMITS2.containers || ed.appsAll() + apps > M.LIMITS2.placements) {
    ed.status('All pages together hold at most 60 boxes and 90 apps. Remove some first.', 'error');
    return;
  }
  let p;
  if (dup) p = M.duplicatePage(ed.doc, ed.page);
  else {
    const v = M.trimName(input instanceof HTMLInputElement ? input.value : '');
    if (!M.pageName(v)) {
      ed.status('Name the page first: ' + ERR.face_page_invalid, 'error');
      return;
    }
    p = M.addPage(ed.doc, ed.catalog, v);
  }
  if (!p) {
    ed.status('Six pages is the most a face holds.', 'error');
    return;
  }
  ed.addMenu = false;
  ed.page = ed.doc.pages.length - 1;
  ed.sel = -1;
  ed.cyc = {};
  ed.vis = {};
  ed.status(
    (dup ? 'Duplicated ' + src.name + ' as ' : 'Added ') +
      p.name +
      '. Give it a time in Schedules or the motion rule in Motion.',
  );
  ed.focusAfterDraw('#fe-page-' + ed.page);
  ed.commit((dup ? 'Duplicated ' : 'Added ') + p.name);
}

/** Rename the page being edited; refused names put the old one back. */
export function renamePage(ed: FaceEditor, value: string): void {
  const cur = ed.pg();
  const v = M.trimName(value);
  if (!M.pageName(v)) {
    ed.status(ERR.face_page_invalid!, 'error');
    ed.redraw();
    return;
  }
  if (v === cur.name) return;
  const old = cur.name;
  cur.name = v;
  ed.commit('Renamed ' + old + ' to ' + v);
}

export function movePage(ed: FaceEditor, d: number): void {
  if (!M.movePage(ed.doc, ed.page, d)) return;
  ed.page += d;
  const side = d < 0 ? 'left' : 'right';
  ed.queueAfterDraw((root) => {
    const b = root.querySelector<HTMLButtonElement>(`[aria-label^="Move"][aria-label$="${side}"]`);
    if (b && !b.disabled) b.focus();
  });
  ed.commit('Moved ' + ed.pg().name + ' ' + side);
}

/** Delete the page being edited, with its page times and the motion rule that showed it. */
export function deletePage(ed: FaceEditor): void {
  const p = ed.pg();
  const r = ed.doc.rules;
  const lost = r.windows.filter((w) => w.page === p.id).length;
  const motion = r.motion.page === p.id;
  if (!M.removePage(ed.doc, ed.page)) return;
  ed.page = Math.max(0, ed.page - 1);
  ed.sel = -1;
  ed.status(
    'Deleted ' +
      p.name +
      (lost ? ', its ' + lost + ' page time' + (lost > 1 ? 's' : '') : '') +
      (motion ? (lost ? ' and' : ',') + ' the motion rule' : '') +
      '. Undo brings it back.',
  );
  ed.commit('Deleted ' + p.name);
}
