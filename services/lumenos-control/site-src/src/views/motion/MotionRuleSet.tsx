// The motion rule: which page, how long it stays, its fades; and the sensor's status.
import { NumberField } from '../face/editor/fields/NumberField';
import { SelectField } from '../face/editor/fields/SelectField';
import type { MotionRule } from '../face/editor/model';
import { clamp, ints, secs } from '../face/editor/numbers';
import { useFaceEditor } from '../face/editor/useFaceEditor';

export function MotionRuleSet() {
  const editor = useFaceEditor();
  const m = editor.doc.rules.motion;
  const pages = editor.doc.pages;
  const set = (what: string, fn: (m: MotionRule) => void) =>
    editor.edit(what, (doc) => fn(doc.rules.motion));
  return (
    <fieldset
      className="fe-set fe-card-set"
      data-at="rules.motion"
      aria-invalid={editor.invalid('rules.motion')}
    >
      <legend>Show a page when someone is in front of the Mirror</legend>
      <SelectField
        id="fe-motion-page"
        label="Page"
        at="rules.motion.page"
        value={m.page === null ? '' : m.page}
        options={[['', 'None'], ...pages.map((p) => [p.id, p.name] as const)]}
        onPick={(v) =>
          set(v === '' ? 'Motion shows no page' : 'Motion shows ' + v, (x) => {
            x.page = v === '' ? null : v;
          })
        }
      />
      <p className="fe-help">
        Choosing Home brings Home back over a scheduled page while someone is in front of the
        Mirror.
      </p>
      {m.page !== null ? (
        <>
          <div className="fe-row2">
            <NumberField
              id="fe-motion-hold"
              label="Stay for"
              at="rules.motion.holdS"
              value={m.holdS}
              min={5}
              max={3600}
              step={1}
              suffix="s"
              onCommit={(v) =>
                set('Stays for ' + ints(v) + ' s', (x) => void (x.holdS = clamp(ints(v), 5, 3600)))
              }
            />
          </div>
          <div className="fe-row2">
            <NumberField
              id="fe-motion-in"
              label="Fade in"
              at="rules.motion.fadeInMs"
              value={m.fadeInMs / 1000}
              min={0}
              max={5}
              step={0.1}
              suffix="s"
              onCommit={(v) =>
                set('Fade in changed', (x) => void (x.fadeInMs = clamp(secs(v), 0, 5000)))
              }
            />
            <NumberField
              id="fe-motion-out"
              label="Fade out"
              at="rules.motion.fadeOutMs"
              value={m.fadeOutMs / 1000}
              min={0}
              max={5}
              step={0.1}
              suffix="s"
              onCommit={(v) =>
                set('Fade out changed', (x) => void (x.fadeOutMs = clamp(secs(v), 0, 5000)))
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
