// An input that commits on the native `change` event (blur, Enter in some types, picker close)
// like the old editor, not on every keystroke as React's onChange would. The text being typed
// is local; after each commit it shows the model's value again, so refused values snap back.
import {
  useCallback,
  useEffect,
  useEffectEvent,
  useRef,
  useState,
  type InputHTMLAttributes,
} from 'react';

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'defaultValue' | 'onChange'> & {
  value: string;
  /** Called with the input's text on each native change. */
  onCommit: (value: string) => void;
  /** Commit on Enter as well (number and text fields). */
  commitOnEnter?: boolean;
  /** Ref callback for the input (focus targets); may return a cleanup. */
  inputRef?: ((element: HTMLInputElement | null) => void | (() => void)) | undefined;
};

export function CommitInput({
  value,
  onCommit,
  commitOnEnter,
  onKeyDown,
  inputRef,
  ...rest
}: Props) {
  const [text, setText] = useState(value);
  const [shown, setShown] = useState(value);
  const ref = useRef<HTMLInputElement | null>(null);

  // A new model value replaces whatever is typed (adjusting state while rendering).
  if (value !== shown) {
    setShown(value);
    setText(value);
  }

  /** Commit `next`; until the model answers, the field shows the model's value again. */
  const commit = (next: string) => {
    setText(value);
    onCommit(next);
  };

  // React has no prop for the native change event; listen for it directly.
  const onNativeChange = useEffectEvent((event: Event) => {
    commit((event.target as HTMLInputElement).value);
  });
  useEffect(() => {
    const input = ref.current;
    if (!input) return;
    const listener = (event: Event) => onNativeChange(event);
    input.addEventListener('change', listener);
    return () => input.removeEventListener('change', listener);
  }, []);

  const attach = useCallback(
    (element: HTMLInputElement | null) => {
      ref.current = element;
      const cleanup = inputRef?.(element);
      return () => {
        ref.current = null;
        if (cleanup) cleanup();
      };
    },
    [inputRef],
  );

  return (
    <input
      ref={attach}
      value={text}
      onChange={(event) => setText(event.currentTarget.value)}
      onKeyDown={(event) => {
        onKeyDown?.(event);
        if (commitOnEnter && event.key === 'Enter') {
          event.preventDefault();
          commit(event.currentTarget.value);
        }
      }}
      {...rest}
    />
  );
}
