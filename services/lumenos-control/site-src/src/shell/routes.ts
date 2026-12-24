// Hash routes. The order here is the rail/nav order.
export const VIEW_IDS = [
  'home',
  'display',
  'face',
  'agents',
  'schedules',
  'motion',
  'updates',
  'services',
  'privacy',
  'voice',
  'connect',
] as const;

export type ViewId = (typeof VIEW_IDS)[number];

/** The view for a hash (without '#'); anything unknown is Home. */
export function viewFromHash(hash: string): ViewId {
  const id = hash.replace(/^#/, '');
  return (VIEW_IDS as readonly string[]).includes(id) ? (id as ViewId) : 'home';
}
