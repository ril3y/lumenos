// The remembered install (restart.ts) in sessionStorage: this tab only, gone when it closes.
// Storage may be refused (private mode); the page then simply forgets across a reload.
import { parseFlight, serializeFlight, STORAGE_KEY, type Flight } from './restart';

export function loadFlight(now = Date.now()): Flight | null {
  try {
    const flight = parseFlight(sessionStorage.getItem(STORAGE_KEY), now);
    if (!flight) sessionStorage.removeItem(STORAGE_KEY);
    return flight;
  } catch {
    return null;
  }
}

export function saveFlight(flight: Flight | null): void {
  try {
    if (flight) sessionStorage.setItem(STORAGE_KEY, serializeFlight(flight));
    else sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // Nothing to do: the flight stays in memory for this page.
  }
}
