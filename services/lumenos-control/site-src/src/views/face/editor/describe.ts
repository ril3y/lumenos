// How the editor names boxes and refusals to the owner.
import { ERR, pageAt, pathOf, windowNumber } from './messages';
import { M, type Catalog, type Container, type FaceDoc } from './model';

/** "Clock", "Keep clear (guide-1)" or the box id. */
export function boxName(container: Container, catalog: Catalog): string {
  const kind = M.kind(container, catalog);
  if (kind === 'slot') return M.TITLES[M.slotApp(container, catalog) ?? ''] ?? '';
  if (kind === 'guide') return 'Keep clear (' + container.id + ')';
  return container.id;
}

/** A box's position, as announced after each move. */
export function boxPlace(container: Container): string {
  const { id, x, y, w, h } = container;
  return `${id}: x ${x} y ${y} w ${w} h ${h}`;
}

/** A refusal as one line, prefixed with where it is (page, box, page time…). */
export function describeRefusal(
  doc: FaceDoc,
  catalog: Catalog,
  refusal: { error: string | undefined; at: string },
): string {
  const at = refusal.at || '';
  const path = pathOf(at);
  const page = doc.pages[pageAt(at)];
  const container = path && page ? page.containers[path.i] : undefined;
  let where = '';
  if (/^rules\.windows\[(\d+)\]/.test(at)) where = 'Page time ' + windowNumber(at) + ': ';
  else if (/^rules\.sleep/.test(at)) where = 'Sleep time: ';
  else if (/^rules\.motion/.test(at)) where = 'Motion: ';
  return (
    (page && doc.pages.length > 1 ? page.name + ' · ' : '') +
    (container ? boxName(container, catalog) + ': ' : '') +
    where +
    ((refusal.error && ERR[refusal.error]) || refusal.error)
  );
}

/** Whether a field at `at` is marked by the invalid path `bad` (it, inside it, or around it). */
export function isMarked(at: string, bad: string | null): boolean {
  if (!bad) return false;
  return at === bad || bad.startsWith(at + '.') || at.startsWith(bad + '.');
}
