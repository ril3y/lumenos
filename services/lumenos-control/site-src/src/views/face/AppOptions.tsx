// One app's options (from the face schema: enums as selects, booleans as ticks, integers as
// number fields).
import { NumberField } from './editor/fields/NumberField';
import { SelectField } from './editor/fields/SelectField';
import { TickField } from './editor/fields/TickField';
import { M, type AppOptions as Options } from './editor/model';
import { clamp, ints } from './editor/numbers';
import { useFaceEditor } from './editor/useFaceEditor';

interface Props {
  index: number;
  j: number;
}

export function AppOptions({ index, j }: Props) {
  const editor = useFaceEditor();
  const a = editor.box(index)!.apps[j]!;
  const spec = M.OPTS[a.app] || {};
  const AT = editor.pa() + `containers[${index}].apps[${j}]`;
  const set = (fn: (opts: Options) => void) =>
    editor.editBox(index, (box) => {
      const app = box.apps[j];
      if (app) fn(app.opts);
    });
  const label = (k: string) => M.OPT_LABELS[k] || k;
  const fields = Object.entries(spec).map(([k, s]) => {
    const id = `fe-o-${j}-${k}`;
    const at = AT + '.opts.' + k;
    if (s.b) {
      return (
        <TickField
          key={k}
          id={id}
          label={label(k)}
          at={at}
          checked={!!a.opts[k]}
          onToggle={(on) => set((o) => void (o[k] = on))}
        />
      );
    }
    if (s.e) {
      return (
        <SelectField
          key={k}
          id={id}
          label={label(k)}
          at={at}
          value={String(a.opts[k])}
          options={s.e.map((v) => [v, label(v)] as const)}
          onPick={(v) => set((o) => void (o[k] = v))}
        />
      );
    }
    const [lo, hi] = s.i ?? [0, 0];
    return (
      <NumberField
        key={k}
        id={id}
        label={label(k)}
        at={at}
        value={Number(a.opts[k])}
        min={lo}
        max={hi}
        step={1}
        onCommit={(v) => set((o) => void (o[k] = clamp(ints(v), lo, hi)))}
      />
    );
  });
  return fields.length ? <div className="fe-opts">{fields}</div> : null;
}
