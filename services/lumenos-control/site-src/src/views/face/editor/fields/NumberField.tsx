// A labelled number field (the old num()): commits on change or Enter, marks itself invalid
// when a check points at its `at`.
import { useFaceEditor } from '../useFaceEditor';
import { CommitInput } from './CommitInput';

interface Props {
  id: string;
  label: string;
  at: string;
  value: number;
  min: number;
  max: number;
  step: number;
  onCommit: (value: string) => void;
  suffix?: string;
}

export function NumberField({ id, label, at, value, min, max, step, onCommit, suffix }: Props) {
  const editor = useFaceEditor();
  return (
    <label className="fe-field" htmlFor={id}>
      <span>{label}</span>
      <span className="fe-num">
        <CommitInput
          id={id}
          type="number"
          inputMode="decimal"
          min={min}
          max={max}
          step={step}
          value={String(value)}
          data-at={at}
          aria-invalid={editor.invalid(at)}
          commitOnEnter
          onCommit={onCommit}
        />
        {suffix ? <small>{suffix}</small> : null}
      </span>
    </label>
  );
}
