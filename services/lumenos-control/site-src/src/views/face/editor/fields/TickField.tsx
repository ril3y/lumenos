// A labelled checkbox (class fe-tick).
import { useFaceEditor } from '../useFaceEditor';

interface Props {
  id: string;
  label: string;
  checked: boolean;
  at?: string;
  onToggle: (checked: boolean) => void;
}

export function TickField({ id, label, checked, at, onToggle }: Props) {
  const editor = useFaceEditor();
  return (
    <label className="fe-tick" htmlFor={id}>
      <input
        id={id}
        type="checkbox"
        checked={checked}
        data-at={at}
        aria-invalid={at ? editor.invalid(at) : undefined}
        onChange={(e) => onToggle(e.target.checked)}
      />
      <span>{label}</span>
    </label>
  );
}
