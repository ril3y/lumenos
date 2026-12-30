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
  'ssh',
  'voice',
  'apps',
  'connect',
] as const;

export type ViewId = (typeof VIEW_IDS)[number];

/** Views whose hash may carry a sub-path after a slash (e.g. #apps/<install>/<tab>). */
const SUB_ROUTED: readonly ViewId[] = ['apps'];

/** The view for a hash (with or without '#'); anything unknown is Home. */
export function viewFromHash(hash: string): ViewId {
  const route = hash.replace(/^#/, '');
  const slash = route.indexOf('/');
  const id = slash < 0 ? route : route.slice(0, slash);
  if (!(VIEW_IDS as readonly string[]).includes(id)) return 'home';
  if (slash >= 0 && !SUB_ROUTED.includes(id as ViewId)) return 'home';
  return id as ViewId;
}

/** The sub-path segments after '#<view>/' (decoded), or [] for a bare '#<view>'. */
export function subPathFromHash(hash: string): string[] {
  const route = hash.replace(/^#/, '');
  const slash = route.indexOf('/');
  if (slash < 0) return [];
  return route
    .slice(slash + 1)
    .split('/')
    .filter(Boolean)
    .map((part) => {
      try {
        return decodeURIComponent(part);
      } catch {
        return '';
      }
    });
}
