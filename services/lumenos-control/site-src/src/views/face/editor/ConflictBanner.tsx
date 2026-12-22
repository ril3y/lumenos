// Shown when the face was saved in another window while this draft was open.
import { useEditorActions, useFaceEditor } from './useFaceEditor';

export function ConflictBanner() {
  const { conflict } = useFaceEditor();
  const { loadTheirs, overwrite } = useEditorActions();
  return (
    <div className="fe-banner" hidden={!conflict} role="alert">
      {conflict ? (
        <>
          <p>
            <b>This face was changed in another window. </b>
            Load theirs to discard your draft, or overwrite it with yours.
          </p>
          <div className="fe-bar-actions">
            <button type="button" className="secondary" onClick={loadTheirs}>
              Load theirs
            </button>
            <button type="button" className="primary" onClick={overwrite}>
              Overwrite with mine
            </button>
          </div>
        </>
      ) : null}
    </div>
  );
}
