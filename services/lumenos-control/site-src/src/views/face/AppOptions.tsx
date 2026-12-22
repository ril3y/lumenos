// One app's options (from the face schema: enums as selects, booleans as ticks, integers as
// number fields).
import { boxPath } from './editor/commands/outcome';
import { NumberField } from './editor/fields/NumberField';
import { SelectField } from './editor/fields/SelectField';
import { TickField } from './editor/fields/TickField';
import { M, type AppOptions as Options } from './editor/model';
import { clamp, ints } from './editor/numbers';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';

interface Props {
  index: number;
  position: number;
}

const labelOf = (key: string) => M.OPT_LABELS[key] || key;

export function AppOptions({ index, position }: Props) {
  const { boxes, pageIndex } = useLoadedEditor();
  const { editBox } = useEditorActions();
  const app = boxes[index]!.apps[position]!;
  const spec = M.OPTS[app.app] || {};
  const at = (key: string) => boxPath(pageIndex, index, `.apps[${position}].opts.${key}`);
  const set = (change: (options: Options) => void) =>
    editBox(index, (box) => {
      const edited = box.apps[position];
      if (edited) change(edited.opts);
    });

  const fields = Object.entries(spec).map(([key, option]) => {
    const id = `fe-o-${position}-${key}`;
    if (option.b) {
      return (
        <TickField
          key={key}
          id={id}
          label={labelOf(key)}
          at={at(key)}
          checked={!!app.opts[key]}
          onToggle={(on) => set((options) => void (options[key] = on))}
        />
      );
    }
    if (option.e) {
      return (
        <SelectField
          key={key}
          id={id}
          label={labelOf(key)}
          at={at(key)}
          value={String(app.opts[key])}
          options={option.e.map((value) => [value, labelOf(value)] as const)}
          onPick={(value) => set((options) => void (options[key] = value))}
        />
      );
    }
    const [min, max] = option.i ?? [0, 0];
    return (
      <NumberField
        key={key}
        id={id}
        label={labelOf(key)}
        at={at(key)}
        value={Number(app.opts[key])}
        min={min}
        max={max}
        step={1}
        onCommit={(text) => set((options) => void (options[key] = clamp(ints(text), min, max)))}
      />
    );
  });
  return fields.length ? <div className="fe-opts">{fields}</div> : null;
}
