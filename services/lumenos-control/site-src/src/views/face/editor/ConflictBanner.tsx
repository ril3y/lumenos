// Shown when the face was saved in another window while this draft was open.
import { useFaceEditor } from './useFaceEditor';

export function ConflictBanner() {
  const editor = useFaceEditor();
  return (
    <div className="fe-banner" hidden={!editor.conflict} role="alert">
      {editor.conflict ? (
        <>
          <p>
            <b>This face was changed in another window. </b>
            Load theirs to discard your draft, or overwrite it with yours.
          </p>
          <div className="fe-bar-actions">
            <button type="button" className="secondary" onClick={() => void editor.loadTheirs()}>
              Load theirs
            </button>
            <button type="button" className="primary" onClick={() => void editor.overwrite()}>
              Overwrite with mine
            </button>
          </div>
        </>
      ) : null}
    </div>
  );
}
