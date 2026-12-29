// Shared helpers for media blocks: which surface a clip plays on and the play request.
import type { AppMedia, InstalledApp, Surface } from '../types';
import type { Act } from './types';

/** Where a clip plays on the Mirror: sounds with a card, videos (silent) full screen. A video
 * has nowhere to play unless the app was granted display:stage (null). */
/** Full-screen app video waits for the Mirror's native stage protocol; the server refuses it
 *  (app_stage_unavailable) until then, so the page offers it to nobody. */
export const STAGE_AVAILABLE = false;

export function surfaceFor(app: InstalledApp, media: AppMedia): Surface | null {
  if (media.kind === 'audio') return 'audio';
  return STAGE_AVAILABLE && app.capabilities.includes('display:stage') ? 'stage' : null;
}

/** Why a clip cannot play on the Mirror, in a few words; null when it can. */
export function blockedReason(app: InstalledApp, media: AppMedia): string | null {
  if (surfaceFor(app, media)) return null;
  if (!STAGE_AVAILABLE)
    return 'Full-screen video on the Mirror is not ready yet, so this clip plays only here.';
  return 'This app was not allowed to use the full screen, so its videos play only here.';
}

export function play(act: Act, media: AppMedia, surface: Surface): Promise<boolean> {
  return act(
    'media.play',
    { media: media.id, surface },
    surface === 'stage'
      ? 'Playing “' + media.title + '” full screen on the Mirror.'
      : 'Playing “' + media.title + '” on the Mirror.',
  );
}

/** The media ids a block lists, in order, that exist in the app; all media when none listed. */
export function listedMedia(app: InstalledApp, ids: unknown): AppMedia[] {
  if (!Array.isArray(ids)) return app.media;
  return ids
    .map((id) => app.media.find((item) => item.id === id))
    .filter((item): item is AppMedia => !!item);
}
