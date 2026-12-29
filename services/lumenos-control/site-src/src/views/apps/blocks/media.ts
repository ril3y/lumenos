// Shared helpers for media blocks: which surface a clip plays on and the play request.
import type { AppMedia, InstalledApp, Surface } from '../types';
import type { Act } from './types';

/** Where a clip plays on the Mirror: sounds with a card, videos (silent) full screen. A video
 * has nowhere to play unless the app was granted display:stage (null). */
export function surfaceFor(app: InstalledApp, media: AppMedia): Surface | null {
  if (media.kind === 'audio') return 'audio';
  return app.capabilities.includes('display:stage') ? 'stage' : null;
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
