// The History tab: the last ten saved faces (revert to one), revert to saved, reset to default.
import { ConfirmButton } from './editor/ConfirmButton';
import { useFaceEditor } from './editor/useFaceEditor';

const when = (ts: number) =>
  new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });

export function HistoryPanel() {
  const editor = useFaceEditor();
  const rows = [...editor.history].sort((a, b) => b.revision - a.revision);
  return (
    <>
      <p className="fe-help">The Mirror keeps the last ten saved faces.</p>
      <ul className="fe-list">
        {rows.length ? (
          rows.map((r) => (
            <li key={r.revision} className="fe-hist">
              <span>
                <b>{'Revision ' + r.revision}</b>
                <small>{when(r.ts)}</small>
              </span>
              {r.revision === editor.revision ? (
                <span className="fe-chip">Current</span>
              ) : (
                <ConfirmButton
                  id={'revert-' + r.revision}
                  label="Revert to this"
                  sure="Confirm revert"
                  onConfirm={() =>
                    void editor.post(
                      '/owner/face/revert',
                      { revision: editor.revision, to: r.revision },
                      'Reverted to revision ' + r.revision + '.',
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
          disabled={!editor.isDirty()}
          onClick={editor.revertToSaved}
        >
          Revert to saved
        </button>
        <ConfirmButton
          id="reset"
          label="Reset to default"
          sure="Confirm reset"
          onConfirm={() =>
            void editor.post(
              '/owner/face/reset',
              { revision: editor.revision },
              'The Mirror is back to the default face.',
            )
          }
        />
      </div>
    </>
  );
}
