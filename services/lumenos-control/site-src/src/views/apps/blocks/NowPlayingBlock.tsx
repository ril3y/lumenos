// What this app is playing on the Mirror, with Stop.
import { Icon } from '../../../components/Icon';
import { SURFACE_TEXT } from '../messages';
import type { BlockProps } from './types';

export function NowPlayingBlock({ app, busy, act }: BlockProps) {
  const playing = app.playing;
  return (
    <div className="app-block app-nowplaying" data-playing={playing ? 'true' : 'false'}>
      <p className="app-block-label">Now playing</p>
      {playing ? (
        <div className="app-nowplaying-row">
          <p className="app-nowplaying-title">
            <span className="app-live" aria-hidden="true" />
            <span>
              <b>{playing.title}</b>
              <small>{SURFACE_TEXT[playing.surface]} on the Mirror</small>
            </span>
          </p>
          <button
            type="button"
            className="danger"
            disabled={busy}
            onClick={() => void act('media.stop', {}, 'Stopped.')}
          >
            <Icon name="stop" />
            Stop
          </button>
        </div>
      ) : (
        <p className="app-nowplaying-idle">Nothing is playing.</p>
      )}
    </div>
  );
}
