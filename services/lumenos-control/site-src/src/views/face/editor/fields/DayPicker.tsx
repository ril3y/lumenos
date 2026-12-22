// Monday-first day checkboxes for a time range.
import { M } from '../model';
import { useField } from '../useField';

export const DAYS = [1, 2, 3, 4, 5, 6, 0] as const;

interface Props {
  id: string;
  at: string;
  days: readonly number[];
  onChange: (days: number[]) => void;
}

export function DayPicker({ id, at, days, onChange }: Props) {
  const field = useField(at);
  const toggle = (day: number, on: boolean) =>
    onChange(on ? [...days, day].sort((a, b) => a - b) : days.filter((d) => d !== day));
  return (
    <fieldset className="fe-days" {...field}>
      <legend>Days</legend>
      {DAYS.map((day) => (
        <label key={day} className="fe-day" htmlFor={id + '-' + day}>
          <input
            id={id + '-' + day}
            type="checkbox"
            checked={days.includes(day)}
            onChange={(event) => toggle(day, event.target.checked)}
          />
          <span>{M.WEEK[day]}</span>
        </label>
      ))}
    </fieldset>
  );
}
