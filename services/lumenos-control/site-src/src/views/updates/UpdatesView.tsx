// Updates: one screen of tiles. Mirror software and operating system each show their version,
// state and last check, with Check now; opening the view checks both by itself, and each tile
// shows its own check and result. An offered update adds an accent install tile. Automatic
// installs are one compact tile; release notes, details and the developer channel sit behind
// sheets, so the page never becomes one long scroll.
import { ViewSection } from '../../shell/ViewSection';
import { Advanced } from './settings/Advanced';
import { AutomaticTile } from './settings/AutomaticTile';
import { useSettled } from './settings/useSettled';
import { useUpdateSettings } from './settings/useUpdateSettings';
import { updatesRunning } from './messages';
import { OsTile } from './OsTile';
import { RestartTile } from './RestartTile';
import { UiTile } from './UiTile';
import { useUpdates } from './useUpdates';

function Reading({ name, title, what }: { name: 'ui' | 'os'; title: string; what: string }) {
  return (
    <div className="upd-part" data-component={name}>
      <section className={'tile upd-tile upd-tile-' + name} aria-label={title}>
        <h3 className="tile-title">{title}</h3>
        <p className="upd-meta" role="status">
          Reading update status…
        </p>
        <progress aria-label={'Reading ' + what + ' update status'} />
      </section>
    </div>
  );
}

export function UpdatesView() {
  const { value, feedback, bodyLocked, refreshLocked, checks, flight, read, request } =
    useUpdates();
  const settled = useSettled(value ? updatesRunning(value.ui, value.os) : false);
  const settings = useUpdateSettings(settled);
  // Saving stays off until a failed read is resolved, so nothing is saved over unknown state.
  const saveLocked = settings.locked || settings.readError !== '';
  const revision = settings.value
    ? `${settings.value.automatic.revision}:${settings.value.developer.revision}`
    : 'none';
  return (
    <ViewSection aria-label="Updates">
      <h2 className="view-name">Updates</h2>
      <div className="upd-grid">
        {value ? (
          <>
            <UiTile
              ui={value.ui}
              locked={bodyLocked}
              run={checks.ui}
              flight={flight}
              onRequest={(op) => void request(op)}
            />
            <OsTile
              os={value.os}
              locked={bodyLocked}
              run={checks.os}
              flight={flight}
              onRequest={(op) => void request(op)}
            />
          </>
        ) : (
          <>
            <Reading name="ui" title="mirror software" what="display" />
            {flight.kind === 'restarting' ||
            flight.kind === 'finishing' ||
            flight.kind === 'overdue' ? (
              // Reloaded while the Mirror restarts: no status yet, but the page knows why.
              <RestartTile view={flight} />
            ) : (
              <Reading name="os" title="operating system" what="system" />
            )}
          </>
        )}
        {settings.value ? (
          <AutomaticTile
            key={revision}
            settings={settings.value}
            locked={saveLocked}
            onSave={(rev, components) => void settings.saveAutomatic(rev, components)}
          />
        ) : (
          <section className="tile upd-auto" aria-label="Automatic installs">
            <h3 className="tile-title">automatic installs</h3>
            <p
              className="upd-meta"
              role="status"
              data-tone={settings.readError ? 'error' : undefined}
            >
              {settings.readError || 'Reading update settings…'}
            </p>
            {settings.readError ? (
              <button
                type="button"
                className="upd-check"
                disabled={settings.locked}
                onClick={() => void settings.read()}
              >
                Try again
              </button>
            ) : null}
          </section>
        )}
        <p className="upd-feedback" role="status" data-tone={feedback.tone}>
          {feedback.text || null}
        </p>
        <div className="upd-foot">
          <Advanced
            settings={settings.value}
            readError={settings.readError}
            feedback={settings.feedback}
            locked={saveLocked}
            onRetry={() => void settings.read()}
            onSave={(rev, enabled, components) =>
              void settings.saveDeveloper(rev, enabled, components)
            }
          />
          <button
            type="button"
            className="ghost upd-refresh"
            data-refresh=""
            disabled={refreshLocked}
            onClick={() => void read()}
          >
            Refresh status
          </button>
        </div>
      </div>
    </ViewSection>
  );
}
