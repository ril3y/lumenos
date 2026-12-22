// Position and size of the selected box in canvas px; refused overlaps put the value back.
import { setBoxRect } from './editor/commands/boxes';
import { boxPath } from './editor/commands/outcome';
import { NumberField } from './editor/fields/NumberField';
import type { Rect } from './editor/model';
import { ints } from './editor/numbers';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';

const FIELDS: readonly [keyof Rect, number, number][] = [
  ['x', 60, 900],
  ['y', 60, 1804],
  ['w', 120, 960],
  ['h', 56, 1800],
];

export function GeometryFields({ index }: { index: number }) {
  const { boxes, pageIndex } = useLoadedEditor();
  const actions = useEditorActions();
  const box = boxes[index]!;

  const commit = (field: keyof Rect, text: string) => {
    const value = ints(text);
    if (Number.isFinite(value)) actions.apply(setBoxRect(actions.target(), index, field, value));
  };

  return (
    <fieldset className="fe-grid4">
      <legend>Position and size (canvas px)</legend>
      {FIELDS.map(([field, min, max]) => (
        <NumberField
          key={field}
          id={'fe-' + field}
          label={field}
          at={boxPath(pageIndex, index, '.' + field)}
          value={box[field]}
          min={min}
          max={max}
          step={1}
          onCommit={(text) => commit(field, text)}
        />
      ))}
    </fieldset>
  );
}
