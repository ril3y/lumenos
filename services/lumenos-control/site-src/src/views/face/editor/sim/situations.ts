// Situations in plain words ("Someone in front", "Asleep"), and the awake and presence settings
// each one stands for. The Mirror page's preview switch and the layout editor's Preview select
// both use these words.
import type { Presence } from '../types';

export type Situation = 'present' | 'absent' | 'unknown' | 'asleep';

export const SITUATION_LABELS: Readonly<Record<Situation, string>> = {
  present: 'Someone in front',
  absent: 'Nobody there',
  unknown: 'Can’t tell',
  asleep: 'Asleep',
};

export interface SituationSettings {
  awake: boolean;
  presence: Presence;
}

/** The simulator settings for a situation (asleep keeps the presence it had). */
export function situationSettings(situation: Situation, presence: Presence): SituationSettings {
  return situation === 'asleep' ? { awake: false, presence } : { awake: true, presence: situation };
}

/** The situation the simulator shows now. */
export function situationOf(awake: boolean, presence: Presence): Situation {
  return awake ? presence : 'asleep';
}
