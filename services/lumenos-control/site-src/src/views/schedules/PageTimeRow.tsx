// One page time: which page, from, to, days; reorder and remove.
import { DayPicker } from '../face/editor/fields/DayPicker';
import { SelectField } from '../face/editor/fields/SelectField';
import { TimeField } from '../face/editor/fields/TimeField';
import { M, type PageWindow } from '../face/editor/model';
import { useFaceEditor } from '../face/editor/useFaceEditor';

export function PageTimeRow({ j }: { j: number }) {
  const editor = useFaceEditor();
  const r = editor.doc.rules;
  const w = r.windows[j]!;
  const others = editor.doc.pages.slice(1);
  const A = 'rules.windows[' + j + ']';
  const set = (what: string, fn: (w: PageWindow) => void) =>
    editor.edit(what, (doc) => {
      const win = doc.rules.windows[j];
      if (win) fn(win);
    });
  const swap = (k: number, what: string) =>
    editor.edit(what, (doc) => {
      const ws = doc.rules.windows;
      [ws[k], ws[j]] = [ws[j]!, ws[k]!];
    });
  return (
    <li className="fe-window" data-at={A} aria-invalid={editor.invalid(A)}>
      <div className="fe-window-head">
        <b>{'Page time ' + (j + 1)}</b>
        <span className="fe-app-tools">
          <button
            type="button"
            className="ghost"
            aria-label={'Move page time ' + (j + 1) + ' up'}
            disabled={j === 0}
            onClick={() => swap(j - 1, 'Page time moved up')}
          >
            ↑
          </button>
          <button
            type="button"
            className="ghost"
            aria-label={'Move page time ' + (j + 1) + ' down'}
            disabled={j === r.windows.length - 1}
            onClick={() => swap(j + 1, 'Page time moved down')}
          >
            ↓
          </button>
          <button
            type="button"
            className="ghost"
            aria-label={'Remove page time ' + (j + 1)}
            onClick={() =>
              editor.edit('Page time removed', (doc) => void doc.rules.windows.splice(j, 1))
            }
          >
            Remove
          </button>
        </span>
      </div>
      <div className="fe-window-grid">
        <SelectField
          id={'fe-w-page-' + j}
          label="Show"
          at={A + '.page'}
          value={w.page}
          options={others.map((p) => [p.id, p.name] as const)}
          onPick={(v) => set('Page time shows ' + v, (x) => void (x.page = v))}
        />
        <TimeField
          id={'fe-w-start-' + j}
          label="From"
          at={A + '.start'}
          value={w.start}
          onCommit={(v) => set('Page time from ' + v, (x) => void (x.start = v))}
        />
        <TimeField
          id={'fe-w-end-' + j}
          label="To"
          at={A + '.end'}
          value={w.end}
          onCommit={(v) => set('Page time until ' + v, (x) => void (x.end = v))}
        />
      </div>
      <DayPicker
        id={'fe-w-day-' + j}
        at={A + '.days'}
        days={w.days}
        onChange={(days) => set('Page time days changed', (x) => void (x.days = days))}
      />
      <p className="fe-help">{M.rangeText(w)}</p>
    </li>
  );
}
