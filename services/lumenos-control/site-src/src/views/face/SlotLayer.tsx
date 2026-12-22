// A system slot's layer: which of the two slots paints on top.
import { useFaceEditor } from './editor/useFaceEditor';

export function SlotLayer({ index }: { index: number }) {
  const editor = useFaceEditor();
  const c = editor.box(index)!;
  const at = editor.pa() + `containers[${index}].z`;
  const setZ = (z: number) =>
    editor.editBox(index, (box) => {
      box.z = z;
    });
  return (
    <div className="fe-field">
      <span>Layer</span>
      <span className="fe-z">
        <button
          type="button"
          className="secondary"
          disabled={c.z <= 0}
          aria-label="Send back"
          onClick={() => setZ(c.z - 1)}
        >
          Back
        </button>
        <output data-at={at} aria-invalid={editor.invalid(at)}>
          {String(c.z)}
        </output>
        <button
          type="button"
          className="secondary"
          disabled={c.z >= 20}
          aria-label="Bring forward"
          onClick={() => setZ(c.z + 1)}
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
