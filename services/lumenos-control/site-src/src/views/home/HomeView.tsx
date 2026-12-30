// Home: status only. Live tiles for the mirror, updates, camera & microphone and agents, each a
// link to its view, and when the Mirror was last checked. Settings live on their own pages.
import { ViewSection } from '../../shell/ViewSection';
import { AgentsTile } from './AgentsTile';
import { MirrorTile } from './MirrorTile';
import { PrivacyTile } from './PrivacyTile';
import { UpdatesTile } from './UpdatesTile';
import { useHomeSummary } from './useHomeSummary';
import { useHomeTiles } from './useHomeTiles';

export function HomeView() {
  const { summary, busy, refresh } = useHomeSummary();
  const { tiles, read } = useHomeTiles();
  return (
    <ViewSection aria-labelledby="h-home">
      <h2 id="h-home" className="view-name">
        Your Mirror
      </h2>
      <div className="home-grid">
        <MirrorTile now={tiles.mirror} connected={!!summary.face.connected} />
        <UpdatesTile status={tiles.updates} />
        <PrivacyTile state={tiles.privacy} />
        <AgentsTile showing={summary.face.showing || []} keyCount={summary.keyCount} />
      </div>
      <p className="home-check">
        <span id="home-checked" aria-live="polite" data-stale={String(summary.stale)}>
          {summary.checked}
        </span>
        <button
          id="home-refresh"
          type="button"
          className="ghost"
          disabled={busy}
          onClick={() => {
            void refresh();
            void read(true);
          }}
        >
          Refresh
        </button>
      </p>
    </ViewSection>
  );
}
