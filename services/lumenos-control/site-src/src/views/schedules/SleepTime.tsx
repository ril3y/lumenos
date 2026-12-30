// Sleep time: the face schedule controls the backlight through the shared power policy.
import { Tile } from '../../components/Tile';
import { BacklightStatus } from '../mirror/BacklightStatus';
import { DayPicker } from '../face/editor/fields/DayPicker';
import { TickField } from '../face/editor/fields/TickField';
import { TimeField } from '../face/editor/fields/TimeField';
import type { Sleep } from '../face/editor/model';
import { useEditorActions, useLoadedEditor } from '../face/editor/useFaceEditor';
import { useField } from '../face/editor/useField';

export function SleepTime() {
  const { doc } = useLoadedEditor();
  const { edit } = useEditorActions();
  const field = useField('rules.sleep');
  const sleep = doc.rules.sleep;
  const set = (what: string, change: (edited: Sleep) => void) =>
    edit(what, (next) => change(next.rules.sleep));
  return (
    <Tile title="sleep time" titleId="tile-sleep-time" className="sched-tile">
      <fieldset className="fe-set sched-set sched-body tile-scroll" {...field}>
        <legend className="visually-hidden">Sleep time</legend>
        <TickField
          id="fe-sleep-on"
          label="Let the face sleep at night"
          checked={sleep.enabled}
          onToggle={(on) =>
            set(on ? 'Sleep time on' : 'Sleep time off', (edited) => void (edited.enabled = on))
          }
        />
        <p className="fe-help">
          Sleep time turns off the backlight. If “Wake when someone is in front” is enabled, motion
          wakes the display for the motion hold, then it sleeps again. The page underneath stays
          chosen.
        </p>
        {sleep.enabled ? <BacklightStatus sleep /> : null}
        {sleep.enabled ? (
          <>
            <div className="fe-row2">
              <TimeField
                id="fe-sleep-start"
                label="From"
                at="rules.sleep.start"
                value={sleep.start}
                onCommit={(time) =>
                  set('Sleep from ' + time, (edited) => void (edited.start = time))
                }
              />
              <TimeField
                id="fe-sleep-end"
                label="To"
                at="rules.sleep.end"
                value={sleep.end}
                onCommit={(time) =>
                  set('Sleep until ' + time, (edited) => void (edited.end = time))
                }
              />
            </div>
            <DayPicker
              id="fe-sleep-day"
              at="rules.sleep.days"
              days={sleep.days}
              onChange={(days) => set('Sleep days changed', (edited) => void (edited.days = days))}
            />
            <TickField
              id="fe-sleep-wake"
              label="Wake when someone is in front"
              checked={sleep.wakeOnMotion}
              onToggle={(on) =>
                set(
                  'Wake on motion ' + (on ? 'on' : 'off'),
                  (edited) => void (edited.wakeOnMotion = on),
                )
              }
            />
            <p className="fe-help">
              Overnight times belong to the day they start: Friday 22:30–6:30 runs into Saturday
              morning.
            </p>
          </>
        ) : null}
      </fieldset>
    </Tile>
  );
}
