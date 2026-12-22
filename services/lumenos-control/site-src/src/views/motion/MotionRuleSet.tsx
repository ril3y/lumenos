// The motion rule: which page, how long it stays, its fades; and the sensor's status.
import { NumberField } from '../face/editor/fields/NumberField';
import { SelectField } from '../face/editor/fields/SelectField';
import type { MotionRule } from '../face/editor/model';
import { clamp, ints, secs } from '../face/editor/numbers';
import { useEditorActions, useLoadedEditor } from '../face/editor/useFaceEditor';
import { useField } from '../face/editor/useField';

export function MotionRuleSet() {
  const { doc } = useLoadedEditor();
  const { edit } = useEditorActions();
  const field = useField('rules.motion');
  const motion = doc.rules.motion;
  const set = (what: string, change: (edited: MotionRule) => void) =>
    edit(what, (next) => change(next.rules.motion));
  return (
    <fieldset className="fe-set fe-card-set" {...field}>
      <legend>Show a page when someone is in front of the Mirror</legend>
      <SelectField
        id="fe-motion-page"
        label="Page"
        at="rules.motion.page"
        value={motion.page === null ? '' : motion.page}
        options={[['', 'None'], ...doc.pages.map((page) => [page.id, page.name] as const)]}
        onPick={(page) =>
          set(page === '' ? 'Motion shows no page' : 'Motion shows ' + page, (edited) => {
            edited.page = page === '' ? null : page;
          })
        }
      />
      <p className="fe-help">
        Choosing Home brings Home back over a scheduled page while someone is in front of the
        Mirror.
      </p>
      {motion.page !== null ? (
        <>
          <div className="fe-row2">
            <NumberField
              id="fe-motion-hold"
              label="Stay for"
              at="rules.motion.holdS"
              value={motion.holdS}
              min={5}
              max={3600}
              step={1}
              suffix="s"
              onCommit={(text) =>
                set(
                  'Stays for ' + ints(text) + ' s',
                  (edited) => void (edited.holdS = clamp(ints(text), 5, 3600)),
                )
              }
            />
          </div>
          <div className="fe-row2">
            <NumberField
              id="fe-motion-in"
              label="Fade in"
              at="rules.motion.fadeInMs"
              value={motion.fadeInMs / 1000}
              min={0}
              max={5}
              step={0.1}
              suffix="s"
              onCommit={(text) =>
                set(
                  'Fade in changed',
                  (edited) => void (edited.fadeInMs = clamp(secs(text), 0, 5000)),
                )
              }
            />
            <NumberField
              id="fe-motion-out"
              label="Fade out"
              at="rules.motion.fadeOutMs"
              value={motion.fadeOutMs / 1000}
              min={0}
              max={5}
              step={0.1}
              suffix="s"
              onCommit={(text) =>
                set(
                  'Fade out changed',
                  (edited) => void (edited.fadeOutMs = clamp(secs(text), 0, 5000)),
                )
              }
            />
          </div>
          <p className="fe-help">
            It shows for the stay time after the motion that started it; more motion during that
            time doesn’t extend it. Motion beats page times; it wakes a sleeping face only if “Wake
            when someone is in front” is on in Schedules.
          </p>
        </>
      ) : null}
      <p className="fe-sensor" role="status">
        <i className="fe-dot" data-state="unknown" />
        Motion sensor not reporting — <a href="#services">turn it on in Services</a>.
      </p>
      <p className="fe-help">
        Turning the sensor on is a separate step; saving the face never does. Mirrors on older
        display software show the scheduled page only.
      </p>
    </fieldset>
  );
}
