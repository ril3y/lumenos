// What the Mirror shows now by its schedule, from GET /owner/face: the saved face and the Mirror's
// own clock and zone (never the browser's). Motion and presence are not predicted.
import { M } from '../face/editor/model';
import type { FaceReply } from '../face/editor/types';

export interface MirrorNow {
  asleep: boolean;
  /** The page's name ("Home", "Morning"). */
  page: string;
}

/** At the moment of the reply; null when the Mirror's clock is not set or the reply has no face to read. */
export function mirrorNow(reply: FaceReply): MirrorNow | null {
  const clock = reply.mirrorTime;
  if (!clock || !clock.clockValid) return null;
  const face = M.normalize(reply.face);
  const home = face.pages[0];
  if (!home) return null;
  const local = { ...M.localTime(clock.epochS, clock.tz), clockValid: true };
  const active = M.activePage(face, local, { state: 'unknown', monoS: 0, generation: 0 }, null);
  const page = face.pages.find((candidate) => candidate.id === active.page) ?? home;
  return { asleep: active.asleep, page: page.name };
}
