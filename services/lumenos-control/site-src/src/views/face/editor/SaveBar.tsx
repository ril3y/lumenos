// The save bar: saved/unsaved state, Undo, Redo, Preview and Save.
import { useFaceEditor } from './useFaceEditor';

export function SaveBar() {
  const editor = useFaceEditor();
  const dirty = editor.isDirty();
  const error = editor.error;
  const state = dirty
    ? 'Unsaved changes'
    : editor.isDefault
      ? 'Saved · default face'
      : 'Saved · revision ' + editor.revision;
  return (
    <div className="fe-bar">
      <p className="fe-state">
        <i className="fe-dot" />
        <span>{state}</span>
      </p>
      <div className="fe-bar-actions">
        <button
          type="button"
          className="ghost"
          aria-keyshortcuts="Control+Z"
          disabled={!editor.undoStack.length}
          onClick={editor.undo}
        >
          Undo
        </button>
        <button
          type="button"
          className="ghost"
          aria-keyshortcuts="Control+Shift+Z"
          disabled={!editor.redoStack.length}
          onClick={editor.redo}
        >
          Redo
        </button>
        <button type="button" className="secondary" onClick={() => void editor.showOnMirror()}>
          Preview
        </button>
        <button
          type="button"
          className="primary"
          disabled={!dirty || !!error || editor.saving}
          title={error ? editor.describe(error) : ''}
          onClick={() => void editor.save()}
        >
          Save
        </button>
      </div>
    </div>
  );
}
