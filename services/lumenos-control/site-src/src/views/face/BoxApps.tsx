// "Apps in this box": stack or cycle, cycle timing, and one row per app.
import { AppRow } from './AppRow';
import { NumberField } from './editor/fields/NumberField';
import { SelectField } from './editor/fields/SelectField';
import type { Mode } from './editor/model';
import { ints, secs } from './editor/numbers';
import { useFaceEditor } from './editor/useFaceEditor';

const MODES = [
  ['stack', 'All, top to bottom'],
  ['cycle', 'One at a time (cycle)'],
] as const;

export function BoxApps({ index }: { index: number }) {
  const editor = useFaceEditor();
  const c = editor.box(index)!;
  const A = editor.pa() + `containers[${index}]`;
  return (
    <fieldset className="fe-set">
      <legend>Apps in this box</legend>
      <SelectField
        id="fe-mode"
        label="Show"
        at={A + '.mode'}
        value={c.mode}
        options={MODES}
        onPick={(v) =>
          editor.editBox(index, (box) => {
            box.mode = v as Mode;
            box.cycle = v === 'cycle' ? box.cycle || { dwellS: 8, crossfadeMs: 400 } : null;
          })
        }
      />
      {c.mode === 'cycle' && c.cycle ? (
        <div className="fe-row2">
          <NumberField
            id="fe-dwell"
            label="Each app for"
            at={A + '.cycle.dwellS'}
            value={c.cycle.dwellS}
            min={3}
            max={600}
            step={1}
            suffix="s"
            onCommit={(v) =>
              editor.editBox(index, (box) => {
                if (box.cycle) box.cycle.dwellS = ints(v);
              })
            }
          />
          <NumberField
            id="fe-xfade"
            label="Crossfade"
            at={A + '.cycle.crossfadeMs'}
            value={c.cycle.crossfadeMs / 1000}
            min={0}
            max={2}
            step={0.1}
            suffix="s"
            onCommit={(v) =>
              editor.editBox(index, (box) => {
                if (box.cycle) box.cycle.crossfadeMs = secs(v);
              })
            }
          />
        </div>
      ) : null}
      <ol className="fe-apps" data-at={A + '.apps'} aria-invalid={editor.invalid(A + '.apps')}>
        {c.apps.map((_, j) => (
          <AppRow key={j} index={index} j={j} />
        ))}
      </ol>
    </fieldset>
  );
}
