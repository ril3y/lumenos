// Moving between sections and tabs replaces the hash (no history entry per click, as before) and
// then shows the new route; a plain hash change from a link inside a view goes through hashchange.
import type { MouseEvent } from 'react';

/** Click handler for an in-app link: replace the hash with `hash` and call `show`. */
export function followLink(event: MouseEvent<HTMLAnchorElement>, hash: string, show: () => void) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
    return;
  event.preventDefault();
  history.replaceState(null, '', hash);
  show();
}
