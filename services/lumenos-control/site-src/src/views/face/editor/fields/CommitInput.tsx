// An input that commits on the native `change` event (blur, Enter in some types, picker close)
// like the old editor, not on every keystroke as React's onChange would. Its text follows the
// model whenever the editor redraws fields, so refused values snap back.
import { useEffect, useLayoutEffect, useRef, type InputHTMLAttributes } from 'react';
import { useLatest } from '../../../../hooks/useLatest';
import { useFaceEditor } from '../useFaceEditor';

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'defaultValue' | 'onChange'> & {
  value: string;
  /** Called with the input's text on each native change. */
  onCommit: (value: string) => void;
  /** Commit on Enter as well (number and text fields). */
  commitOnEnter?: boolean;
};

export function CommitInput({ value, onCommit, commitOnEnter, onKeyDown, ...rest }: Props) {
  const editor = useFaceEditor();
  const ref = useRef<HTMLInputElement>(null);
  const commit = useLatest(onCommit);
  const sync = editor.sync;

  useLayoutEffect(() => {
    const el = ref.current;
    if (el && el.value !== value) el.value = value;
  }, [value, sync]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onChange = () => commit.current(el.value);
    el.addEventListener('change', onChange);
    return () => el.removeEventListener('change', onChange);
  }, [commit]);

  return (
    <input
      ref={ref}
      defaultValue={value}
      onKeyDown={(e) => {
        onKeyDown?.(e);
        if (commitOnEnter && e.key === 'Enter') {
          e.preventDefault();
          commit.current(e.currentTarget.value);
        }
      }}
      {...rest}
    />
  );
}
