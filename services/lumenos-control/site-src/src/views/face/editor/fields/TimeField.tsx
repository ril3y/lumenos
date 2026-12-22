// A labelled HH:MM time field; an incomplete time puts the saved value back.
import { useField } from '../useField';
import { CommitInput } from './CommitInput';

interface Props {
  id: string;
  label: string;
  at: string;
  value: string;
  onCommit: (value: string) => void;
}

export function TimeField({ id, label, at, value, onCommit }: Props) {
  const { ref, ...field } = useField(at);
  return (
    <label className="fe-field" htmlFor={id}>
      <span>{label}</span>
      <CommitInput
        id={id}
        type="time"
        step={60}
        required
        value={value}
        inputRef={ref}
        {...field}
        onCommit={(time) => {
          if (/^\d\d:\d\d$/.test(time)) onCommit(time);
        }}
      />
    </label>
  );
}
