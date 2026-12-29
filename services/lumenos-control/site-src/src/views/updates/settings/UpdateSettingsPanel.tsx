// "Update settings" on the Updates view: automatic installs and the developer channel. It loads
// and fails on its own, so the update panels above it stay usable whatever happens here.
import { AutomaticForm } from './AutomaticForm';
import { DeveloperBadge } from './DeveloperBadge';
import { DeveloperForm } from './DeveloperForm';
import { useUpdateSettings } from './useUpdateSettings';

/** `refresh` changes when an update finished or rolled back on this page. */
export function UpdateSettingsPanel({ refresh }: { refresh: number }) {
  const { value, readError, feedback, locked, read, saveAutomatic, saveDeveloper } =
    useUpdateSettings(refresh);
  // Forms re-mount on each new root revision, so drafts always start from what is in force.
  // Saving stays off until a failed read is resolved, so nothing is saved over unknown state.
  const saveLocked = locked || readError !== '';
  const key = value ? `${value.automatic.revision}:${value.developer.revision}` : 'none';
  return (
    <article className="upd-panel" data-component="settings" aria-label="Update settings">
      <h2>Update settings</h2>
      {value ? <DeveloperBadge settings={value} /> : null}
      <p className="upd-feedback" role="status" data-tone={feedback.tone}>
        {feedback.text || null}
      </p>
      {readError ? (
        <div className="upd-settings-error">
          <p className="hint" data-tone="error">
            {readError}
          </p>
          <button type="button" className="secondary" disabled={locked} onClick={() => void read()}>
            Try again
          </button>
        </div>
      ) : null}
      {value ? (
        <div className="upd-settings" key={key}>
          <AutomaticForm
            settings={value}
            locked={saveLocked}
            onSave={(revision, components) => void saveAutomatic(revision, components)}
          />
          <DeveloperForm
            settings={value}
            locked={saveLocked}
            onSave={(revision, enabled, components) =>
              void saveDeveloper(revision, enabled, components)
            }
          />
        </div>
      ) : readError ? null : (
        <p role="status" className="hint">
          Reading update settings…
        </p>
      )}
    </article>
  );
}
