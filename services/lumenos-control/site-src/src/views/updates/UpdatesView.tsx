// Updates: signed display-software updates, the OS slot and (future) apps.
import { ViewSection } from '../../shell/ViewSection';
import { AppsPanel } from './AppsPanel';
import { OsPanel } from './OsPanel';
import { UiPanel } from './UiPanel';
import { useUpdates } from './useUpdates';

export function UpdatesView() {
  const { value, feedback, bodyLocked, refreshLocked, read, request } = useUpdates();
  return (
    <ViewSection aria-label="Updates">
      <header className="view-head">
        <h1>Updates</h1>
        <p className="lede">Check signed display updates and see what is installed.</p>
        <button
          type="button"
          className="secondary"
          data-refresh=""
          disabled={refreshLocked}
          onClick={() => void read()}
        >
          Refresh status
        </button>
      </header>
      <p className="upd-feedback" role="status" data-tone={feedback.tone}>
        {feedback.text || null}
      </p>
      <div className="upd-body">
        {value ? (
          <>
            <UiPanel ui={value.ui} locked={bodyLocked} onRequest={(op) => void request(op)} />
            <OsPanel os={value.os} />
            <AppsPanel />
          </>
        ) : null}
      </div>
    </ViewSection>
  );
}
