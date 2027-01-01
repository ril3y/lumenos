// The install in flight for the Updates view: remembers it across a reload (flightStore), turns
// each status answer into what the tiles show (restart.ts) and says each change once through the
// site's status line. useUpdates makes the requests; this hook only decides and remembers.
import { useRef, useState } from 'react';
import { useStatus } from '../../hooks/useStatus';
import { loadFlight, saveFlight } from './flightStore';
import {
  beginFlight,
  heldOutcome,
  outcomeText,
  restoredView,
  pollDelay,
  step,
  waitText,
  type Flight,
  type FlightPart,
  type FlightView,
  type Reading,
} from './restart';

const NONE: FlightView = { kind: 'none' };

export function useFlight() {
  const status = useStatus();
  // After a reload mid-restart the remembered flight is all there is: show it before any answer.
  const [restored] = useState<FlightView>(() => restoredView(loadFlight(), Date.now()));
  const [view, setView] = useState<FlightView>(restored);
  const flight = useRef<Flight | null | undefined>(undefined);
  const shown = useRef<FlightView>(restored);

  function current(): Flight | null {
    if (flight.current === undefined) flight.current = loadFlight();
    return flight.current;
  }

  function show(next: FlightView): void {
    const before = shown.current;
    shown.current = next;
    setView(next);
    const changed =
      before.kind !== next.kind ||
      (before.kind === 'restarting' &&
        next.kind === 'restarting' &&
        before.retrying !== next.retrying);
    if (!changed) return;
    const waiting = waitText(next);
    if (waiting) status(waiting.headline, next.kind === 'overdue' ? 'error' : 'info');
    const result = outcomeText(next);
    if (result) status(result.text);
  }

  /** One status answer. Returns what the page shows now. */
  function observe(reading: Reading): FlightView {
    const next = step(current(), reading, Date.now());
    flight.current = next.flight;
    saveFlight(next.flight);
    // A shown result stays only while the Mirror's record is the one it came from: any failed
    // read, new job, check or later state ends it, so a real error is never hidden behind it.
    if (next.view.kind === 'none' && shown.current.kind === 'outcome') {
      const held = heldOutcome(shown.current, reading);
      if (held.kind !== 'outcome') show(held);
      return held;
    }
    // Signed out: the sign-in screen carries the message; the tiles keep what they showed.
    if (next.view.kind === 'sign-in') return next.view;
    show(next.view);
    return next.view;
  }

  /** The Mirror accepted an install from this page. */
  function begin(part: FlightPart, from?: string | null, to?: string | null): void {
    flight.current = beginFlight(part, from, to, Date.now());
    saveFlight(flight.current);
    show({ kind: 'installing', part });
  }

  /** The view was opened again, or a check or install was asked for: an earlier result is over. */
  function settle(): void {
    if (shown.current.kind === 'outcome') show(NONE);
  }

  /** When to read again for this view, or null to stop. */
  function delay(next: FlightView, visible: boolean): number | null {
    return pollDelay(next, Date.now(), visible);
  }

  return { view, shown, observe, begin, settle, delay, pending: () => current() !== null };
}
