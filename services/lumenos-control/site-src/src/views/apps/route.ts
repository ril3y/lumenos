// The Apps view's own routes: #apps (Installed), #apps/store, #apps/<install>[/<tab>].
// Install ids are app data, so they are always URI-encoded in the hash.

export type AppsRoute =
  { kind: 'installed' } | { kind: 'store' } | { kind: 'app'; install: string; tab: string | null };

/** Route from the decoded sub-path segments after '#apps/'. */
export function routeFromParts(parts: readonly string[]): AppsRoute {
  const [first, second] = parts;
  if (!first || first === 'installed') return { kind: 'installed' };
  if (first === 'store' && parts.length === 1) return { kind: 'store' };
  return { kind: 'app', install: first, tab: second || null };
}

export function hashOf(route: AppsRoute): string {
  if (route.kind === 'installed') return '#apps';
  if (route.kind === 'store') return '#apps/store';
  const base = '#apps/' + encodeURIComponent(route.install);
  return route.tab ? base + '/' + encodeURIComponent(route.tab) : base;
}

/** Same-origin owner routes for an installed app's media (poster image or clip). */
export function mediaUrl(install: string, media: string, part: 'poster' | 'clip'): string {
  return (
    '/owner/apps/' +
    encodeURIComponent(install) +
    '/media/' +
    encodeURIComponent(media) +
    '/' +
    part
  );
}
