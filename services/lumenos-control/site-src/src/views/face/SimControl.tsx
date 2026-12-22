// One labelled simulator select (class fe-ctl).
import type { Choice } from './editor/fields/SelectField';

interface Props {
  id: string;
  label: string;
  value: string | number;
  options: readonly Choice[];
  onPick: (value: string) => void;
}

export function SimControl({ id, label, value, options, onPick }: Props) {
  return (
    <label className="fe-ctl" htmlFor={id}>
      <span>{label}</span>
      <select id={id} value={String(value)} onChange={(event) => onPick(event.target.value)}>
        {options.map(([v, text]) => (
          <option key={String(v)} value={String(v)}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
}
