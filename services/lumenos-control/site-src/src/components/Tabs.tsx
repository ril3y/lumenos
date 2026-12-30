// A row of tabs (role="tablist") with arrow-key movement (Apps sections, an app's own tabs, Updates).
// Labels may be app text: plain text only.
import type { KeyboardEvent } from 'react';

export interface TabItem {
  key: string;
  label: string;
  /** A small marker after the label, e.g. "needs OK". */
  note?: string;
}

interface Props {
  label: string;
  items: readonly TabItem[];
  selected: string;
  onSelect: (key: string) => void;
  className?: string;
  /** id prefix tying each tab to the panel it controls. */
  idPrefix: string;
}

export function Tabs({ label, items, selected, onSelect, className, idPrefix }: Props) {
  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    const index = items.findIndex((item) => item.key === selected);
    const next = items[(index + step + items.length) % items.length];
    if (!next) return;
    event.preventDefault();
    onSelect(next.key);
    const tab = document.getElementById(idPrefix + '-tab-' + next.key);
    tab?.focus();
  };
  return (
    <div
      className={className ? 'tabs ' + className : 'tabs'}
      role="tablist"
      aria-label={label}
      onKeyDown={onKey}
    >
      {items.map((item) => {
        const on = item.key === selected;
        return (
          <button
            key={item.key}
            id={idPrefix + '-tab-' + item.key}
            type="button"
            role="tab"
            aria-selected={on}
            aria-controls={idPrefix + '-panel'}
            tabIndex={on ? 0 : -1}
            onClick={() => onSelect(item.key)}
          >
            <span className="tab-label">{item.label}</span>
            {item.note ? <span className="tab-note">{item.note}</span> : null}
          </button>
        );
      })}
    </div>
  );
}
