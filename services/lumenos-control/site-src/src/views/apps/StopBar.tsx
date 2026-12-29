// Sticky at the bottom of the app frame while this app plays anything on the Mirror.
import { Icon } from '../../components/Icon';
import type { Act } from './blocks/types';
import { SURFACE_TEXT } from './messages';
import type { InstalledApp } from './types';

export function StopBar({ app, busy, act }: { app: InstalledApp; busy: boolean; act: Act }) {
  const playing = app.playing;
  if (!playing) return null;
  return (
    <div className="app-stopbar" role="region" aria-label="Playing on the Mirror">
      <p>
        <span className="app-live" aria-hidden="true" />
        <span className="app-stopbar-text">
          <b>{playing.title}</b> · {SURFACE_TEXT[playing.surface]} on the Mirror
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
  );
}
