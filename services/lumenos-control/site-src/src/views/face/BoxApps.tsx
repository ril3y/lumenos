// "Apps in this box": stack or cycle, cycle timing, and one row per app.
import { AppRow } from './AppRow';
import { boxPath } from './editor/commands/outcome';
import { NumberField } from './editor/fields/NumberField';
import { SelectField } from './editor/fields/SelectField';
import type { Mode } from './editor/model';
import { ints, secs } from './editor/numbers';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';
import { useField } from './editor/useField';

const MODES = [
  ['stack', 'All, top to bottom'],
  ['cycle', 'One at a time (cycle)'],
] as const;

export function BoxApps({ index }: { index: number }) {
  const { boxes, pageIndex } = useLoadedEditor();
  const { editBox } = useEditorActions();
  const box = boxes[index]!;
  const at = (rest: string) => boxPath(pageIndex, index, rest);
  const list = useField(at('.apps'));
  return (
    <fieldset className="fe-set">
      <legend>Apps in this box</legend>
      <SelectField
        id="fe-mode"
        label="Show"
        at={at('.mode')}
        value={box.mode}
        options={MODES}
        onPick={(mode) =>
          editBox(index, (edited) => {
            edited.mode = mode as Mode;
            edited.cycle =
              mode === 'cycle' ? edited.cycle || { dwellS: 8, crossfadeMs: 400 } : null;
          })
        }
      />
      {box.mode === 'cycle' && box.cycle ? (
        <div className="fe-row2">
          <NumberField
            id="fe-dwell"
            label="Each app for"
            at={at('.cycle.dwellS')}
            value={box.cycle.dwellS}
            min={3}
            max={600}
            step={1}
            suffix="s"
            onCommit={(text) =>
              editBox(index, (edited) => {
                if (edited.cycle) edited.cycle.dwellS = ints(text);
              })
            }
          />
          <NumberField
            id="fe-xfade"
            label="Crossfade"
            at={at('.cycle.crossfadeMs')}
            value={box.cycle.crossfadeMs / 1000}
            min={0}
            max={2}
            step={0.1}
            suffix="s"
            onCommit={(text) =>
              editBox(index, (edited) => {
                if (edited.cycle) edited.cycle.crossfadeMs = secs(text);
              })
            }
          />
        </div>
      ) : null}
      <ol className="fe-apps" {...list}>
        {box.apps.map((app, position) => (
          <AppRow key={app.app} index={index} position={position} />
        ))}
      </ol>
    </fieldset>
  );
}
