// A labelled checkbox (class fe-tick).
import { useField } from '../useField';

interface Props {
  id: string;
  label: string;
  checked: boolean;
  at?: string;
  onToggle: (checked: boolean) => void;
}

export function TickField({ id, label, checked, at, onToggle }: Props) {
  const field = useField(at);
  return (
    <label className="fe-tick" htmlFor={id}>
      <input
        id={id}
        type="checkbox"
        checked={checked}
        {...field}
        onChange={(event) => onToggle(event.target.checked)}
      />
      <span>{label}</span>
    </label>
  );
}
