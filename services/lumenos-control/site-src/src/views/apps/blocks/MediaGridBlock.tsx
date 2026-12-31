// Big tiles that play a clip on the Mirror with one tap. Sounds play with a card on the Mirror;
// videos play full screen with their sound, so they need the app's full-screen permission.
import { Icon } from '../../../components/Icon';
import { durationText, KIND_TEXT } from '../messages';
import type { AppMedia } from '../types';
import { blockedReason, listedMedia, play, STAGE_TEXT, surfaceFor } from './media';
import type { BlockProps } from './types';

export function MediaGridBlock({ app, block, busy, act }: BlockProps) {
  const items = listedMedia(app, block.media);
  if (!items.length) return <p className="app-block app-block-quiet">No clips to play.</p>;
  return (
    <ul className="app-block app-grid" aria-label="Play on the Mirror">
      {items.map((media: AppMedia) => {
        const surface = surfaceFor(app, media);
        const blocked = blockedReason(app, media);
        const live = app.playing?.media === media.id;
        return (
          <li key={media.id} className="app-tile" data-live={live}>
            <button
              type="button"
              className="app-tile-main"
              disabled={busy || surface === null}
              title={blocked ?? (surface === 'stage' ? STAGE_TEXT : undefined)}
              onClick={() => {
                if (surface) void play(act, media, surface);
              }}
            >
              <Icon name={media.kind === 'video' ? 'video' : 'sound'} />
              <span className="app-tile-title">{media.title}</span>
              <span className="app-tile-meta">
                {KIND_TEXT[media.kind]} · {durationText(media.seconds)}
                {surface === 'stage' ? ' · full screen' : ''}
                {surface === null ? ' · plays only here' : ''}
                {live ? ' · playing' : ''}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
