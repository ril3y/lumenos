// A system slot's layer: which of the two slots paints on top.
import { boxPath } from './editor/commands/outcome';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';
import { useField } from './editor/useField';

export function SlotLayer({ index }: { index: number }) {
  const { boxes, pageIndex } = useLoadedEditor();
  const { editBox } = useEditorActions();
  const field = useField(boxPath(pageIndex, index, '.z'));
  const { z } = boxes[index]!;
  const setLayer = (layer: number) =>
    editBox(index, (box) => {
      box.z = layer;
    });
  return (
    <div className="fe-field">
      <span>Layer</span>
      <span className="fe-z">
        <button
          type="button"
          className="secondary"
          disabled={z <= 0}
          aria-label="Send back"
          onClick={() => setLayer(z - 1)}
        >
          Back
        </button>
        <output {...field}>{String(z)}</output>
        <button
          type="button"
          className="secondary"
          disabled={z >= 20}
          aria-label="Bring forward"
          onClick={() => setLayer(z + 1)}
        >
          Forward
        </button>
      </span>
      <small className="fe-help">
        Both system slots paint above every box; the higher layer paints above the other slot.
        Notifications win a tie.
      </small>
    </div>
  );
}
