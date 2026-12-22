// A labelled select (the old pick()).
import { useFaceEditor } from '../useFaceEditor';

export type Choice = readonly [value: string | number, label: string, disabled?: boolean];

interface Props {
  id: string;
  label: string;
  at?: string;
  value: string | number;
  options: readonly Choice[];
  onPick: (value: string) => void;
  disabled?: boolean;
}

export function SelectField({ id, label, at, value, options, onPick, disabled }: Props) {
  const editor = useFaceEditor();
  return (
    <label className="fe-field" htmlFor={id}>
      <span>{label}</span>
      <select
        id={id}
        data-at={at}
        aria-invalid={at ? editor.invalid(at) : undefined}
        disabled={disabled}
        value={String(value)}
        onChange={(e) => onPick(e.target.value)}
      >
        {options.map(([v, text, off]) => (
          <option key={String(v)} value={String(v)} disabled={off}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
}
