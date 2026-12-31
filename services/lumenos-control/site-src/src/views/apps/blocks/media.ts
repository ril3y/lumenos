// Shared helpers for media blocks: which surface a clip plays on and the play request.
import type { AppMedia, InstalledApp, Surface } from '../types';
import type { Act } from './types';

/** The Mirror shows an app video full screen with the sound the app paired it with. */
export const STAGE_AVAILABLE = true;

/** What the owner is told a full-screen clip does on the Mirror. */
export const STAGE_TEXT = 'Plays full screen on the Mirror with its sound';

/** Where a clip plays on the Mirror: sounds with a card, videos full screen with their sound. A
 * video has nowhere to play (null) unless the Mirror says it can show it (it has a sound) and
 * the owner allowed this app the full screen. */
export function surfaceFor(app: InstalledApp, media: AppMedia): Surface | null {
  if (media.kind === 'audio') return 'audio';
  return STAGE_AVAILABLE &&
    media.stage === true &&
    app.granted?.capabilities.includes('display:stage')
    ? 'stage'
    : null;
}

/** Why a clip cannot play on the Mirror, in a few words; null when it can. */
export function blockedReason(app: InstalledApp, media: AppMedia): string | null {
  if (surfaceFor(app, media)) return null;
  if (!STAGE_AVAILABLE || media.stage !== true)
    return 'This video has no sound to play with on the Mirror, so it plays only here.';
  if (!app.capabilities.includes('display:stage'))
    return 'This app did not ask to use the full screen, so its videos play only here.';
  return 'You did not allow this app to use the full screen, so its videos play only here. To change that, turn the app off, then allow it again with that box ticked.';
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
