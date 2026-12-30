// Microphone input gain slider and its Save button. The slider is uncontrolled (as before): it
// starts at the confirmed percent and is reset whenever the card is rebuilt from a new state.
import { useRef, useState } from 'react';

interface Props {
  percent: number | undefined;
  /** Locked while a request runs or after a failed read. */
  locked: boolean;
  allowed: boolean;
  onSave: (percent: number) => void;
}

export function GainControl({ percent, locked, allowed, onSave }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [shown, setShown] = useState(String(percent));
  const disabled = locked || !allowed;
  return (
    <>
      <label className="field privacy-gain">
        <span className="privacy-gain-name">Microphone input gain</span>
        <input
          ref={input}
          type="range"
          min={0}
          max={100}
          step={1}
          defaultValue={percent}
          disabled={disabled}
          aria-label="Microphone input gain"
          onInput={(event) => setShown(event.currentTarget.value)}
        />
        <output>{shown + '%'}</output>
      </label>
      <button
        type="button"
        className="secondary"
        disabled={disabled}
        onClick={() => onSave(Number(input.current?.value))}
      >
        Save gain
      </button>
    </>
  );
}
