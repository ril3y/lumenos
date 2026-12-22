// Sleep time: when the face sleeps (agent cards and notifications still show).
import { DayPicker } from '../face/editor/fields/DayPicker';
import { TickField } from '../face/editor/fields/TickField';
import { TimeField } from '../face/editor/fields/TimeField';
import type { Sleep } from '../face/editor/model';
import { useFaceEditor } from '../face/editor/useFaceEditor';

export function SleepTime() {
  const editor = useFaceEditor();
  const sl = editor.doc.rules.sleep;
  const set = (what: string, fn: (s: Sleep) => void) =>
    editor.edit(what, (doc) => fn(doc.rules.sleep));
  return (
    <fieldset
      className="fe-set fe-card-set"
      data-at="rules.sleep"
      aria-invalid={editor.invalid('rules.sleep')}
    >
      <legend>Sleep time</legend>
      <TickField
        id="fe-sleep-on"
        label="Let the face sleep at night"
        checked={sl.enabled}
        onToggle={(on) =>
          set(on ? 'Sleep time on' : 'Sleep time off', (s) => void (s.enabled = on))
        }
      />
      <p className="fe-help">
        While asleep the glass shows only agent cards and notifications. The page that would show
        underneath stays chosen.
      </p>
      {sl.enabled ? (
        <>
          <div className="fe-row2">
            <TimeField
              id="fe-sleep-start"
              label="From"
              at="rules.sleep.start"
              value={sl.start}
              onCommit={(v) => set('Sleep from ' + v, (s) => void (s.start = v))}
            />
            <TimeField
              id="fe-sleep-end"
              label="To"
              at="rules.sleep.end"
              value={sl.end}
              onCommit={(v) => set('Sleep until ' + v, (s) => void (s.end = v))}
            />
          </div>
          <DayPicker
            id="fe-sleep-day"
            at="rules.sleep.days"
            days={sl.days}
            onChange={(days) => set('Sleep days changed', (s) => void (s.days = days))}
          />
          <TickField
            id="fe-sleep-wake"
            label="Wake when someone is in front"
            checked={sl.wakeOnMotion}
            onToggle={(on) =>
              set('Wake on motion ' + (on ? 'on' : 'off'), (s) => void (s.wakeOnMotion = on))
            }
          />
          <p className="fe-help">
            Overnight times belong to the day they start: Friday 22:30–6:30 runs into Saturday
            morning.
          </p>
        </>
      ) : null}
    </fieldset>
  );
}
