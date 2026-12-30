// One page time: which page, from, to, days; reorder and remove.
import { Icon } from '../../components/Icon';
import { DayPicker } from '../face/editor/fields/DayPicker';
import { SelectField } from '../face/editor/fields/SelectField';
import { TimeField } from '../face/editor/fields/TimeField';
import { M, type PageWindow } from '../face/editor/model';
import { useEditorActions, useLoadedEditor } from '../face/editor/useFaceEditor';
import { useField } from '../face/editor/useField';

/** `index`: the page time's place in the list (its number is index + 1). */
export function PageTimeRow({ index }: { index: number }) {
  const { doc } = useLoadedEditor();
  const { edit } = useEditorActions();
  const at = 'rules.windows[' + index + ']';
  const row = useField(at);
  const { windows } = doc.rules;
  const window = windows[index]!;
  const others = doc.pages.slice(1);
  const number = index + 1;

  const set = (what: string, change: (edited: PageWindow) => void) =>
    edit(what, (next) => {
      const edited = next.rules.windows[index];
      if (edited) change(edited);
    });
  const swapWith = (other: number, what: string) =>
    edit(what, (next) => {
      const list = next.rules.windows;
      [list[other], list[index]] = [list[index]!, list[other]!];
    });

  return (
    <li className="fe-window" {...row}>
      <div className="fe-window-head">
        <b>{'Page time ' + number}</b>
        <span className="fe-app-tools">
          <button
            type="button"
            className="ghost fe-step fe-step-up"
            aria-label={'Move page time ' + number + ' up'}
            disabled={index === 0}
            onClick={() => swapWith(index - 1, 'Page time moved up')}
          >
            <Icon name="back" />
          </button>
          <button
            type="button"
            className="ghost fe-step fe-step-down"
            aria-label={'Move page time ' + number + ' down'}
            disabled={index === windows.length - 1}
            onClick={() => swapWith(index + 1, 'Page time moved down')}
          >
            <Icon name="back" />
          </button>
          <button
            type="button"
            className="ghost"
            aria-label={'Remove page time ' + number}
            onClick={() =>
              edit('Page time removed', (next) => void next.rules.windows.splice(index, 1))
            }
          >
            Remove
          </button>
        </span>
      </div>
      <div className="fe-window-grid">
        <SelectField
          id={'fe-w-page-' + index}
          label="Show"
          at={at + '.page'}
          value={window.page}
          options={others.map((page) => [page.id, page.name] as const)}
          onPick={(page) => set('Page time shows ' + page, (edited) => void (edited.page = page))}
        />
        <TimeField
          id={'fe-w-start-' + index}
          label="From"
          at={at + '.start'}
          value={window.start}
          onCommit={(time) => set('Page time from ' + time, (edited) => void (edited.start = time))}
        />
        <TimeField
          id={'fe-w-end-' + index}
          label="To"
          at={at + '.end'}
          value={window.end}
          onCommit={(time) => set('Page time until ' + time, (edited) => void (edited.end = time))}
        />
      </div>
      <DayPicker
        id={'fe-w-day-' + index}
        at={at + '.days'}
        days={window.days}
        onChange={(days) => set('Page time days changed', (edited) => void (edited.days = days))}
      />
      <p className="fe-help">{M.rangeText(window)}</p>
    </li>
  );
}
