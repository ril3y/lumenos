// A segmented control: a labelled role="group" of toggle buttons with aria-pressed.
// `selected` may be null so no option shows as chosen (e.g. a half-off service).

export interface SegmentedOption<T extends string> {
  value: T;
  label: string;
  disabled?: boolean;
  ariaLabel?: string;
}

interface Props<T extends string> {
  /** Accessible name of the group, e.g. "Start mode for Motion sensor". */
  label: string;
  options: readonly SegmentedOption<T>[];
  selected: T | null;
  onSelect: (value: T) => void;
  className?: string;
  optionClassName?: string;
}

export function Segmented<T extends string>({
  label,
  options,
  selected,
  onSelect,
  className,
  optionClassName,
}: Props<T>) {
  return (
    <div className={className} role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          className={optionClassName}
          aria-pressed={selected === option.value}
          aria-label={option.ariaLabel}
          disabled={option.disabled}
          onClick={() => onSelect(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
