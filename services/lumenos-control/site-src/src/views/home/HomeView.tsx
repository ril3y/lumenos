// Home: whether the display is reporting, what agents are showing, and the key settings.
import { useOwnerState } from '../../hooks/useOwnerState';
import { ViewSection } from '../../shell/ViewSection';
import { AtAGlance } from './AtAGlance';
import { FaceStatus } from './FaceStatus';
import { ShowingList } from './ShowingList';
import { useHomeSummary } from './useHomeSummary';

export function HomeView() {
  const { settings } = useOwnerState();
  const { summary, busy, refresh } = useHomeSummary();
  return (
    <ViewSection aria-labelledby="h-home">
      <header className="view-head">
        <h2 id="h-home" className="view-name">
          Your Mirror
        </h2>
        <FaceStatus connected={!!summary.face.connected} />
        <p className="home-check">
          <span id="home-checked" aria-live="polite" data-stale={String(summary.stale)}>
            {summary.checked}
          </span>{' '}
          <button
            id="home-refresh"
            type="button"
            className="secondary"
            disabled={busy}
            onClick={() => void refresh()}
          >
            Refresh
          </button>
        </p>
      </header>
      <h2>Active agent messages</h2>
      <ShowingList showing={summary.face.showing || []} />
      <h2>At a glance</h2>
      <AtAGlance settings={settings} keyCount={summary.keyCount} />
    </ViewSection>
  );
}
