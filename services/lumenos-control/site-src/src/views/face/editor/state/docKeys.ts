// Stable React keys for the parts of a face that have no id of their own (page times). Every
// edit works on a clone (cloneDoc), and the clone's page times inherit their originals' keys
// before the edit runs, so a key follows its page time through reorders and removals.
import type { FaceDoc, PageWindow } from '../model';

const keys = new WeakMap<PageWindow, string>();
let next = 0;

/** The page time's key, assigned on first use. */
export function windowKey(window: PageWindow): string {
  let key = keys.get(window);
  if (key === undefined) {
    key = 'w' + next++;
    keys.set(window, key);
  }
  return key;
}

/**
 * A deep copy of `doc` to edit in place (the shared face-model helpers such as addPage and
 * moveApp mutate their argument). The committed document is never mutated.
 */
export function cloneDoc(doc: FaceDoc): FaceDoc {
  const copy = structuredClone(doc);
  doc.rules.windows.forEach((window, j) => {
    const twin = copy.rules.windows[j];
    if (twin) keys.set(twin, windowKey(window));
  });
  return copy;
}
