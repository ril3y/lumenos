// Monday-first day checkboxes for a time range.
import { M } from '../model';
import { useFaceEditor } from '../useFaceEditor';

export const DAYS = [1, 2, 3, 4, 5, 6, 0] as const;

interface Props {
  id: string;
  at: string;
  days: readonly number[];
  onChange: (days: number[]) => void;
}

export function DayPicker({ id, at, days, onChange }: Props) {
  const editor = useFaceEditor();
  return (
    <fieldset className="fe-days" data-at={at} aria-invalid={editor.invalid(at)}>
      <legend>Days</legend>
      {DAYS.map((d) => (
        <label key={d} className="fe-day" htmlFor={id + '-' + d}>
          <input
            id={id + '-' + d}
            type="checkbox"
            checked={days.includes(d)}
            onChange={(e) =>
              onChange(
                e.target.checked ? [...days, d].sort((a, b) => a - b) : days.filter((x) => x !== d),
              )
            }
          />
          <span>{M.WEEK[d]}</span>
        </label>
      ))}
    </fieldset>
  );
}
