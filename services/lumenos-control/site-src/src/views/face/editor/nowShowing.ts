// "Now showing": a schedule prediction from the Mirror's clock and zone (never the browser's),
// with the saved face. Motion isn't predicted.
import { M, type FaceDoc } from './model';
import type { MirrorClock } from './types';

export type NowLine =
  | { kind: 'unset'; home: string }
  | { kind: 'known'; lead: string; next: string | null; note: string };

export function nowShowing(face: FaceDoc, c: MirrorClock, now: number): NowLine {
  const epoch = c.epochS + Math.floor((Math.max(now, c.at) - c.at) / 1000);
  const name = (id: string) => (face.pages.find((p) => p.id === id) || face.pages[0]!).name;
  if (!c.clockValid) return { kind: 'unset', home: face.pages[0]!.name };
  const at = (e: number) =>
    M.activePage(
      face,
      { ...M.localTime(e, c.tz), clockValid: true },
      { state: 'unknown', monoS: 0, generation: 0 },
      null,
    );
  const r = at(epoch);
  const lead = r.asleep
    ? 'The Mirror is asleep now'
    : 'The Mirror is showing ' + name(r.page) + ' now';
  // The next edge that changes what shows (an edge inside another window changes nothing); a
  // week of edges at most.
  let edge = epoch - (epoch % 60);
  let b = r.nextBoundary;
  let n = null;
  for (let k = 0; b !== null && k < 64; k++) {
    edge += b * 60;
    n = at(edge);
    if (n.page !== r.page || n.asleep !== r.asleep) break;
    b = n.nextBoundary;
    n = null;
  }
  let next: string | null = null;
  if (n) {
    const l = M.localTime(edge, c.tz);
    const t = Math.floor(l.minute / 60) + ':' + String(l.minute % 60).padStart(2, '0');
    const day = l.day === M.localTime(epoch, c.tz).day ? '' : ' ' + M.WEEK[l.day];
    next =
      ' · ' +
      (n.asleep
        ? 'sleeps at ' + t + day
        : r.asleep
          ? 'wakes to ' + name(n.page) + ' at ' + t + day
          : name(n.page) + ' at ' + t + day);
  }
  const note =
    'Schedule prediction from the Mirror’s clock (' +
    c.tz +
    '), saved face' +
    (face.rules.motion.page ? '; motion isn’t predicted' : '') +
    '.';
  return { kind: 'known', lead, next, note };
}
