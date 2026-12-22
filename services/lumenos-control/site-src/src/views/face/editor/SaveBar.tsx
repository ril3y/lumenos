// The save bar: saved/unsaved state, Undo, Redo, Preview and Save.
import { useEditorActions, useLoadedEditor } from './useFaceEditor';

export function SaveBar() {
  const { dirty, error, isDefault, revision, canUndo, canRedo, saving, describe } =
    useLoadedEditor();
  const { undo, redo, showOnMirror, save } = useEditorActions();
  const state = dirty
    ? 'Unsaved changes'
    : isDefault
      ? 'Saved · default face'
      : 'Saved · revision ' + revision;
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
          disabled={!canUndo}
          onClick={undo}
        >
          Undo
        </button>
        <button
          type="button"
          className="ghost"
          aria-keyshortcuts="Control+Shift+Z"
          disabled={!canRedo}
          onClick={redo}
        >
          Redo
        </button>
        <button type="button" className="secondary" onClick={showOnMirror}>
          Preview
        </button>
        <button
          type="button"
          className="primary"
          disabled={!dirty || !!error || saving}
          title={error ? describe(error) : ''}
          onClick={save}
        >
          Save
        </button>
      </div>
    </div>
  );
}
