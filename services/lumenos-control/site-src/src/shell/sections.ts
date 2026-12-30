// Nav section names and icons, in rail order (routes.ts owns the ids and their tabs).
import type { IconName } from '../components/Icon';
import { SECTION_IDS, type SectionId } from './routes';

export interface SectionDefinition {
  id: SectionId;
  /** Nav link text (also its accessible name); the view title is its lowercase form. */
  label: string;
  icon: IconName;
}

const NAMES: Record<SectionId, Omit<SectionDefinition, 'id'>> = {
  home: { label: 'Home', icon: 'home' },
  mirror: { label: 'Mirror', icon: 'mirror' },
  schedule: { label: 'Schedule', icon: 'clock' },
  privacy: { label: 'Privacy', icon: 'privacy' },
  agents: { label: 'Agents', icon: 'agents' },
  apps: { label: 'Apps', icon: 'apps' },
  updates: { label: 'Updates', icon: 'updates' },
  system: { label: 'System', icon: 'system' },
};

export const SECTIONS: readonly SectionDefinition[] = SECTION_IDS.map((id) => ({
  id,
  ...NAMES[id],
}));

/** The phone bar's sections; the rest go in its More sheet. */
export const PHONE_BAR: readonly SectionId[] = ['home', 'mirror', 'schedule', 'updates'];

export function sectionLabel(id: SectionId): string {
  return NAMES[id].label;
}
