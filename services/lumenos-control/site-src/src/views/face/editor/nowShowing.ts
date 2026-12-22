// "Now showing": a schedule prediction from the Mirror's clock and zone (never the browser's),
// with the saved face. Motion isn't predicted.
import { M, type FaceDoc } from './model';
import type { MirrorClock } from './types';

export type NowLine =
  | { kind: 'unset'; home: string }
  | { kind: 'known'; lead: string; next: string | null; note: string };

/** At most a week of schedule edges is searched for the next change. */
const MAX_EDGES = 64;

export function nowShowing(face: FaceDoc, clock: MirrorClock, now: number): NowLine {
  const home = face.pages[0]!;
  if (!clock.clockValid) return { kind: 'unset', home: home.name };
  const epoch = clock.epochS + Math.floor((Math.max(now, clock.at) - clock.at) / 1000);
  const nameOf = (id: string) => (face.pages.find((page) => page.id === id) || home).name;
  const activeAt = (epochS: number) =>
    M.activePage(
      face,
      { ...M.localTime(epochS, clock.tz), clockValid: true },
      { state: 'unknown', monoS: 0, generation: 0 },
      null,
    );
  const current = activeAt(epoch);
  const lead = current.asleep
    ? 'The Mirror is asleep now'
    : 'The Mirror is showing ' + nameOf(current.page) + ' now';

  // The next edge that changes what shows (an edge inside another window changes nothing).
  let edge = epoch - (epoch % 60);
  let minutesToEdge = current.nextBoundary;
  let upcoming = null;
  for (let step = 0; minutesToEdge !== null && step < MAX_EDGES; step++) {
    edge += minutesToEdge * 60;
    upcoming = activeAt(edge);
    if (upcoming.page !== current.page || upcoming.asleep !== current.asleep) break;
    minutesToEdge = upcoming.nextBoundary;
    upcoming = null;
  }

  let next: string | null = null;
  if (upcoming) {
    const local = M.localTime(edge, clock.tz);
    const time = Math.floor(local.minute / 60) + ':' + String(local.minute % 60).padStart(2, '0');
    const day = local.day === M.localTime(epoch, clock.tz).day ? '' : ' ' + M.WEEK[local.day];
    const when = time + day;
    next =
      ' · ' +
      (upcoming.asleep
        ? 'sleeps at ' + when
        : current.asleep
          ? 'wakes to ' + nameOf(upcoming.page) + ' at ' + when
          : nameOf(upcoming.page) + ' at ' + when);
  }
  const note =
    'Schedule prediction from the Mirror’s clock (' +
    clock.tz +
    '), saved face' +
    (face.rules.motion.page ? '; motion isn’t predicted' : '') +
    '.';
  return { kind: 'known', lead, next, note };
}
