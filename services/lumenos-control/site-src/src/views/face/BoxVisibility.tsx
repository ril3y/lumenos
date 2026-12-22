// When the selected box shows: always, or when someone is in front (with fades and hold).
import { NumberField } from './editor/fields/NumberField';
import { SelectField } from './editor/fields/SelectField';
import type { Visibility } from './editor/model';
import { ints, secs } from './editor/numbers';
import { useFaceEditor } from './editor/useFaceEditor';

const WHEN = [
  ['always', 'Always'],
  ['presence', 'When someone is in front'],
] as const;
const UNKNOWN = [
  ['show', 'Show'],
  ['hide', 'Hide'],
] as const;

export function BoxVisibility({ index }: { index: number }) {
  const editor = useFaceEditor();
  const v = editor.box(index)!.visibility;
  const VA = editor.pa() + `containers[${index}].visibility`;
  const set = (fn: (vis: Visibility) => void) => editor.editBox(index, (box) => fn(box.visibility));
  return (
    <fieldset className="fe-set">
      <legend>Visibility</legend>
      <SelectField
        id="fe-when"
        label="Show"
        at={VA + '.when'}
        value={v.when}
        options={WHEN}
        onPick={(x) => set((vis) => void (vis.when = x as Visibility['when']))}
      />
      {v.when === 'presence' ? (
        <>
          <div className="fe-row2">
            <NumberField
              id="fe-fadein"
              label="Fade in"
              at={VA + '.fadeInMs'}
              value={v.fadeInMs / 1000}
              min={0}
              max={10}
              step={0.1}
              suffix="s"
              onCommit={(x) => set((vis) => void (vis.fadeInMs = secs(x)))}
            />
            <NumberField
              id="fe-fadeout"
              label="Fade out"
              at={VA + '.fadeOutMs'}
              value={v.fadeOutMs / 1000}
              min={0}
              max={10}
              step={0.1}
              suffix="s"
              onCommit={(x) => set((vis) => void (vis.fadeOutMs = secs(x)))}
            />
          </div>
          <div className="fe-row2">
            <NumberField
              id="fe-hold"
              label="Stay after motion"
              at={VA + '.holdS'}
              value={v.holdS}
              min={5}
              max={3600}
              step={1}
              suffix="s"
              onCommit={(x) => set((vis) => void (vis.holdS = ints(x)))}
            />
            <SelectField
              id="fe-unknown"
              label="If presence is unknown"
              at={VA + '.onUnknown'}
              value={v.onUnknown}
              options={UNKNOWN}
              onPick={(x) => set((vis) => void (vis.onUnknown = x as Visibility['onUnknown']))}
            />
          </div>
          <p className="fe-help">
            Motion reaches the Mirror about 4 to 5 seconds after it happens.
          </p>
          {v.onUnknown === 'hide' ? (
            <p className="fe-help" data-tone="warn">
              Hidden until a presence sensor is enabled.
            </p>
          ) : null}
        </>
      ) : null}
    </fieldset>
  );
}
