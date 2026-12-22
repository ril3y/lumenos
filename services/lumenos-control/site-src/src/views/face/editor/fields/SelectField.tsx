// A labelled select (the old pick()).
import { useField } from '../useField';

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
  const field = useField(at);
  return (
    <label className="fe-field" htmlFor={id}>
      <span>{label}</span>
      <select
        id={id}
        {...field}
        disabled={disabled}
        value={String(value)}
        onChange={(event) => onPick(event.target.value)}
      >
        {options.map(([option, text, off]) => (
          <option key={String(option)} value={String(option)} disabled={off}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
}
