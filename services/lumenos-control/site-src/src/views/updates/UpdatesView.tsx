// Updates: signed display-software and system (A/B) updates, and (future) apps.
import { ViewSection } from '../../shell/ViewSection';
import { AppsPanel } from './AppsPanel';
import { OsPanel } from './OsPanel';
import { UpdateSettingsPanel } from './settings/UpdateSettingsPanel';
import { useSettled } from './settings/useSettled';
import { updatesRunning } from './messages';
import { UiPanel } from './UiPanel';
import { useUpdates } from './useUpdates';

export function UpdatesView() {
  const { value, feedback, bodyLocked, refreshLocked, read, request } = useUpdates();
  const settled = useSettled(value ? updatesRunning(value.ui, value.os) : false);
  return (
    <ViewSection aria-label="Updates">
      <header className="view-head">
        <h1>Updates</h1>
        <p className="lede">
          Check for signed updates over Wi-Fi, see what each one changes, and install it.
        </p>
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
            <OsPanel os={value.os} locked={bodyLocked} onRequest={(op) => void request(op)} />
            <AppsPanel />
          </>
        ) : (
          <>
            <article className="upd-panel" aria-label="Mirror display software">
              <h2>Mirror display software</h2>
              <p role="status">Reading update status…</p>
              <progress aria-label="Reading display update status" />
            </article>
            <article className="upd-panel" aria-label="Operating system">
              <h2>Operating system</h2>
              <p role="status">Reading update status…</p>
              <progress aria-label="Reading system update status" />
            </article>
          </>
        )}
        <UpdateSettingsPanel refresh={settled} />
      </div>
    </ViewSection>
  );
}
