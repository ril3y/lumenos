// Hash routes. A hash names a nav section (#mirror, #schedule, #system…) and, for sections with
// sub-tabs, the tab after a slash (#schedule/motion, #system/ssh). Each section tab shows one
// view (a registry entry, keyed by ViewId). Old one-view hashes (#display, #ssh…) are aliases.

/** The views (registry entries). Each renders <section id="view-<id>">. */
export const VIEW_IDS = [
  'home',
  'mirror',
  'face',
  'agents',
  'schedules',
  'motion',
  'updates',
  'services',
  'privacy',
  'ssh',
  'networks',
  'voice',
  'apps',
  'connect',
  'camera',
] as const;

export type ViewId = (typeof VIEW_IDS)[number];

/** The nav sections, in rail order. */
export const SECTION_IDS = [
  'home',
  'mirror',
  'schedule',
  'privacy',
  'agents',
  'apps',
  'updates',
  'system',
] as const;

export type SectionId = (typeof SECTION_IDS)[number];

export interface SectionTab {
  /** The sub-path after '#<section>/'; the first tab is also the bare '#<section>'. */
  key: string;
  view: ViewId;
}

/** Each section's tabs; the first is its default. */
export const SECTION_TABS: Record<SectionId, readonly SectionTab[]> = {
  home: [{ key: 'home', view: 'home' }],
  mirror: [
    { key: 'mirror', view: 'mirror' },
    { key: 'edit', view: 'face' },
    { key: 'look', view: 'camera' },
  ],
  schedule: [
    { key: 'schedules', view: 'schedules' },
    { key: 'motion', view: 'motion' },
  ],
  privacy: [{ key: 'privacy', view: 'privacy' }],
  agents: [{ key: 'agents', view: 'agents' }],
  apps: [{ key: 'apps', view: 'apps' }],
  updates: [{ key: 'updates', view: 'updates' }],
  system: [
    { key: 'services', view: 'services' },
    { key: 'ssh', view: 'ssh' },
    { key: 'networks', view: 'networks' },
    { key: 'voice', view: 'voice' },
    { key: 'connect', view: 'connect' },
  ],
};

/** Sections whose hash may carry a free sub-path for the view itself (e.g. #apps/<install>/<tab>). */
const SUB_ROUTED: readonly SectionId[] = ['apps'];

/** Old hashes (exact, with no sub-path) and where they go now. */
const ALIASES: Readonly<Record<string, string>> = {
  display: 'mirror',
  face: 'mirror',
  schedules: 'schedule',
  motion: 'schedule/motion',
  services: 'system/services',
  ssh: 'system/ssh',
  voice: 'system/voice',
  connect: 'system/connect',
};

export interface Route {
  section: SectionId;
  view: ViewId;
}

const HOME: Route = { section: 'home', view: 'home' };

/** The route without '#', with an old alias replaced by its current hash. */
export function canonicalRoute(hash: string): string {
  const route = hash.replace(/^#/, '');
  return ALIASES[route] ?? route;
}

/** The section and view for a hash (with or without '#'); anything unknown is Home. */
export function routeFromHash(hash: string): Route {
  const route = canonicalRoute(hash);
  const slash = route.indexOf('/');
  const id = slash < 0 ? route : route.slice(0, slash);
  if (!(SECTION_IDS as readonly string[]).includes(id)) return HOME;
  const section = id as SectionId;
  const tabs = SECTION_TABS[section];
  const first = tabs[0] as SectionTab;
  if (slash < 0 || SUB_ROUTED.includes(section)) return { section, view: first.view };
  const sub = route.slice(slash + 1);
  const tab = tabs.find((candidate) => candidate.key === sub);
  return tab ? { section, view: tab.view } : HOME;
}

/** The view for a hash (with or without '#'); anything unknown is Home. */
export function viewFromHash(hash: string): ViewId {
  return routeFromHash(hash).view;
}

/** The section that shows a view. */
export function sectionOf(view: ViewId): SectionId {
  const found = SECTION_IDS.find((section) =>
    SECTION_TABS[section].some((tab) => tab.view === view),
  );
  return found ?? 'home';
}

/** The current hash for a view, e.g. '#schedule/motion' (the bare '#<section>' for a default tab). */
export function hashForView(view: ViewId): string {
  const section = sectionOf(view);
  const tabs = SECTION_TABS[section];
  return tabs[0]?.view === view
    ? '#' + section
    : '#' + section + '/' + (tabs.find((tab) => tab.view === view)?.key ?? '');
}

/** The sub-path segments after '#<section>/' (decoded), or [] for a bare '#<section>'. */
export function subPathFromHash(hash: string): string[] {
  const route = canonicalRoute(hash);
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
