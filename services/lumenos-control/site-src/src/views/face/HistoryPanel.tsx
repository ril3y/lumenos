// The History tab: the last ten saved faces (revert to one), revert to saved, reset to default.
import { ConfirmButton } from './editor/ConfirmButton';
import { useEditorActions, useFaceEditor } from './editor/useFaceEditor';

const when = (ts: number) =>
  new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });

export function HistoryPanel() {
  const { history, revision, dirty, saving } = useFaceEditor();
  const { post, revertToSaved } = useEditorActions();
  const rows = [...history].sort((a, b) => b.revision - a.revision);
  return (
    <>
      <p className="fe-help">The Mirror keeps the last ten saved faces.</p>
      <ul className="fe-list">
        {rows.length ? (
          rows.map((row) => (
            <li key={row.revision} className="fe-hist">
              <span>
                <b>{'Revision ' + row.revision}</b>
                <small>{when(row.ts)}</small>
              </span>
              {row.revision === revision ? (
                <span className="fe-chip">Current</span>
              ) : (
                <ConfirmButton
                  id={'revert-' + row.revision}
                  label="Revert to this"
                  sure="Confirm revert"
                  onConfirm={() =>
                    post(
                      '/owner/face/revert',
                      { revision, to: row.revision },
                      'Reverted to revision ' + row.revision + '.',
                    )
                  }
                />
              )}
            </li>
          ))
        ) : (
          <li className="fe-empty">Nothing saved yet. The Mirror shows the default face.</li>
        )}
      </ul>
      <div className="actions">
        <button
          type="button"
          className="secondary"
          disabled={!dirty || saving}
          onClick={revertToSaved}
        >
          Revert to saved
        </button>
        <ConfirmButton
          id="reset"
          label="Reset to default"
          sure="Confirm reset"
          onConfirm={() =>
            post('/owner/face/reset', { revision }, 'The Mirror is back to the default face.')
          }
        />
      </div>
    </>
  );
}
