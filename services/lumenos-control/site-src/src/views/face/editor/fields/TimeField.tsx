// A labelled HH:MM time field; incomplete times put the saved value back.
import { useFaceEditor } from '../useFaceEditor';
import { CommitInput } from './CommitInput';

interface Props {
  id: string;
  label: string;
  at: string;
  value: string;
  onCommit: (value: string) => void;
}

export function TimeField({ id, label, at, value, onCommit }: Props) {
  const editor = useFaceEditor();
  return (
    <label className="fe-field" htmlFor={id}>
      <span>{label}</span>
      <CommitInput
        id={id}
        type="time"
        step={60}
        required
        value={value}
        data-at={at}
        aria-invalid={editor.invalid(at)}
        onCommit={(v) => {
          if (/^\d\d:\d\d$/.test(v)) onCommit(v);
          else editor.render();
        }}
      />
    </label>
  );
}
