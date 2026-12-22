// Position and size of the selected box in canvas px; refused overlaps put the value back.
import { blocked } from './editor/board';
import { NumberField } from './editor/fields/NumberField';
import type { Rect } from './editor/model';
import { ints } from './editor/numbers';
import { useFaceEditor } from './editor/useFaceEditor';

const FIELDS: readonly [keyof Rect, number, number][] = [
  ['x', 60, 900],
  ['y', 60, 1804],
  ['w', 120, 960],
  ['h', 56, 1800],
];

export function GeometryFields({ index }: { index: number }) {
  const editor = useFaceEditor();
  const c = editor.box(index)!;
  const at = editor.pa() + `containers[${index}]`;

  const commit = (f: keyof Rect, v: string) => {
    const n = ints(v);
    if (!Number.isFinite(n)) return editor.render();
    const r = { x: c.x, y: c.y, w: c.w, h: c.h, [f]: n };
    const hits = blocked(editor, index, r);
    if (hits.length) {
      editor.status('Boxes can’t overlap: ' + hits.join(', ') + ' is in the way.', 'error');
      return editor.render();
    }
    editor.editBox(index, (box) => {
      box[f] = n;
    });
  };

  return (
    <fieldset className="fe-grid4">
      <legend>Position and size (canvas px)</legend>
      {FIELDS.map(([f, lo, hi]) => (
        <NumberField
          key={f}
          id={'fe-' + f}
          label={f}
          at={at + '.' + f}
          value={c[f]}
          min={lo}
          max={hi}
          step={1}
          onCommit={(v) => commit(f, v)}
        />
      ))}
    </fieldset>
  );
}
