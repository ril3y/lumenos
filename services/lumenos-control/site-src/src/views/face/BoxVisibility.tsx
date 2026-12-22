// When the selected box shows: always, or when someone is in front (with fades and hold).
import { boxPath } from './editor/commands/outcome';
import { NumberField } from './editor/fields/NumberField';
import { SelectField } from './editor/fields/SelectField';
import type { Visibility } from './editor/model';
import { ints, secs } from './editor/numbers';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';

const WHEN = [
  ['always', 'Always'],
  ['presence', 'When someone is in front'],
] as const;
const UNKNOWN = [
  ['show', 'Show'],
  ['hide', 'Hide'],
] as const;

export function BoxVisibility({ index }: { index: number }) {
  const { boxes, pageIndex } = useLoadedEditor();
  const { editBox } = useEditorActions();
  const visibility = boxes[index]!.visibility;
  const at = (field: string) => boxPath(pageIndex, index, '.visibility.' + field);
  const set = (change: (edited: Visibility) => void) =>
    editBox(index, (box) => change(box.visibility));
  return (
    <fieldset className="fe-set">
      <legend>Visibility</legend>
      <SelectField
        id="fe-when"
        label="Show"
        at={at('when')}
        value={visibility.when}
        options={WHEN}
        onPick={(when) => set((edited) => void (edited.when = when as Visibility['when']))}
      />
      {visibility.when === 'presence' ? (
        <>
          <div className="fe-row2">
            <NumberField
              id="fe-fadein"
              label="Fade in"
              at={at('fadeInMs')}
              value={visibility.fadeInMs / 1000}
              min={0}
              max={10}
              step={0.1}
              suffix="s"
              onCommit={(text) => set((edited) => void (edited.fadeInMs = secs(text)))}
            />
            <NumberField
              id="fe-fadeout"
              label="Fade out"
              at={at('fadeOutMs')}
              value={visibility.fadeOutMs / 1000}
              min={0}
              max={10}
              step={0.1}
              suffix="s"
              onCommit={(text) => set((edited) => void (edited.fadeOutMs = secs(text)))}
            />
          </div>
          <div className="fe-row2">
            <NumberField
              id="fe-hold"
              label="Stay after motion"
              at={at('holdS')}
              value={visibility.holdS}
              min={5}
              max={3600}
              step={1}
              suffix="s"
              onCommit={(text) => set((edited) => void (edited.holdS = ints(text)))}
            />
            <SelectField
              id="fe-unknown"
              label="If presence is unknown"
              at={at('onUnknown')}
              value={visibility.onUnknown}
              options={UNKNOWN}
              onPick={(choice) =>
                set((edited) => void (edited.onUnknown = choice as Visibility['onUnknown']))
              }
            />
          </div>
          <p className="fe-help">
            Motion reaches the Mirror about 4 to 5 seconds after it happens.
          </p>
          {visibility.onUnknown === 'hide' ? (
            <p className="fe-help" data-tone="warn">
              Hidden until a presence sensor is enabled.
            </p>
          ) : null}
        </>
      ) : null}
    </fieldset>
  );
}
