// What the Mirror is doing now, and what each preview stands for, worked out from the evidence
// the owner site already reads: /owner/state (renderer heartbeat, agent messages, presence,
// display awake), the saved face and the Mirror's clock. Pure; the hooks and parts draw from it.
import type { PresenceReading, ShowingMessage } from '../../api/types';
import { M, type FaceDoc } from '../face/editor/model';
import type { MirrorClock, Overlay, Presence } from '../face/editor/types';

/** The preview switch: Live, or a situation previewed with the saved face. */
export type Preview = 'live' | 'present' | 'absent' | 'asleep';

export const PREVIEWS: readonly { value: Preview; label: string }[] = [
  { value: 'live', label: 'Live' },
  { value: 'present', label: 'Someone in front' },
  { value: 'absent', label: 'Nobody there' },
  { value: 'asleep', label: 'Asleep' },
];

/** The last confirmed reading of the Mirror (from /owner/state). */
export interface LiveReading {
  /** The renderer's heartbeat is fresh (not proof the glass is lit). */
  connected: boolean;
  showing: readonly ShowingMessage[];
  /** The display is known awake (false for asleep or unknown). */
  awake: boolean;
  presence: PresenceReading | null;
}

/** Presence as the face uses it: motion within the motion rule's hold counts as someone there. */
export function livePresence(reading: PresenceReading | null, holdS: number): Presence {
  if (!reading || reading.status !== 'fresh') return 'unknown';
  return reading.motion_age_s !== null && reading.motion_age_s < holdS ? 'present' : 'absent';
}

/** The agent overlay the live messages make: full screen over a card over notifications. */
export function liveOverlay(showing: readonly ShowingMessage[]): Overlay {
  const has = (placement: string) => showing.some((message) => message.placement === placement);
  return has('stage') ? 'stage' : has('card') ? 'main' : has('toast') ? 'toasts' : 'none';
}

/** The Mirror's local time now, from its clock reading (never the browser's zone). */
function mirrorNow(clock: MirrorClock | null, now: number) {
  if (!clock || !clock.clockValid) return { day: 0, minute: 0, clockValid: false };
  const epoch = clock.epochS + Math.floor((Math.max(now, clock.at) - clock.at) / 1000);
  return { ...M.localTime(epoch, clock.tz), clockValid: true };
}

/** Which page shows, and whether the schedule has the Mirror asleep, for a presence. */
export function activePage(
  face: FaceDoc,
  clock: MirrorClock | null,
  now: number,
  presence: Presence,
  motionAgeS: number | null,
): { index: number; asleep: boolean } {
  const sensed =
    presence === 'present'
      ? { state: 'present', monoS: 1e6, generation: 0, lastMotionAgeS: motionAgeS ?? 0 }
      : { state: presence, monoS: 1e6, generation: 0 };
  const active = M.activePage(face, mirrorNow(clock, now), sensed, null);
  const index = face.pages.findIndex((page) => page.id === active.page);
  return { index: Math.max(0, index), asleep: active.asleep };
}

/** What the live view draws for a preview: the page, awake or asleep, presence, agent overlay. */
export interface Scene {
  page: number;
  awake: boolean;
  presence: Presence;
  overlay: Overlay;
}

export function sceneFor(
  preview: Preview,
  face: FaceDoc,
  clock: MirrorClock | null,
  now: number,
  reading: LiveReading | null,
): Scene {
  if (preview === 'live') {
    const presence = livePresence(reading?.presence ?? null, face.rules.motion.holdS);
    const motion = reading?.presence?.motion_age_s ?? null;
    const shown = activePage(face, clock, now, presence, motion);
    // The display's own evidence wins; without a reading, the schedule's prediction.
    const awake = reading?.connected ? reading.awake : !shown.asleep;
    return {
      page: shown.index,
      awake,
      presence,
      overlay: reading?.connected ? liveOverlay(reading.showing) : 'none',
    };
  }
  const presence: Presence = preview === 'present' ? 'present' : 'absent';
  const shown = activePage(face, clock, now, presence, 0);
  return {
    page: shown.index,
    awake: preview !== 'asleep' && !shown.asleep,
    presence,
    overlay: 'none',
  };
}

export const PRESENCE_WORDS: Readonly<Record<Presence, string>> = {
  present: 'Someone in front',
  absent: 'Nobody there',
  unknown: 'Presence not reporting',
};
