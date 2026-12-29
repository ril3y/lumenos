// A two-step button: the first press arms it (red, "Confirm …") for 5 s; the second runs it.
// Self-contained, for views outside the face editor (which keeps its own shared armed state).
import { useEffect, useState } from 'react';

interface Props {
  label: string;
  sure: string;
  disabled?: boolean;
  /** Extra accessible name, e.g. "Remove Boo" when the visible label is just "Remove". */
  ariaLabel?: string;
  onConfirm: () => void;
}

export function ConfirmButton({ label, sure, disabled, ariaLabel, onConfirm }: Props) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const timer = window.setTimeout(() => setArmed(false), 5000);
    return () => window.clearTimeout(timer);
  }, [armed]);
  return (
    <button
      type="button"
      className={armed ? 'danger' : 'secondary'}
      disabled={disabled}
      aria-label={armed ? undefined : ariaLabel}
      onClick={() => {
        if (!armed) {
          setArmed(true);
          return;
        }
        setArmed(false);
        onConfirm();
      }}
    >
      {armed ? sure : label}
    </button>
  );
}
