// One page's tab in the page bar (roving tabindex; arrows, Home and End move between tabs).
import type { ReactNode } from 'react';
import { pageTabAt } from './editor/commands/pages';
import type { Page } from './editor/model';
import { useField } from './editor/useField';

interface Props {
  page: Page;
  index: number;
  selected: boolean;
  onSelect: () => void;
  /** Handle a navigation key; true when it moved. */
  onStep: (key: string) => boolean;
  /** The page's rule badges. */
  children: ReactNode;
}

export function PageTab({ page, index, selected, onSelect, onStep, children }: Props) {
  const field = useField(pageTabAt(index));
  return (
    <button
      type="button"
      role="tab"
      id={'fe-page-' + index}
      className="fe-pagetab"
      aria-selected={selected ? 'true' : 'false'}
      tabIndex={selected ? 0 : -1}
      data-page={page.id}
      {...field}
      onClick={onSelect}
      onKeyDown={(event) => {
        if (onStep(event.key)) event.preventDefault();
      }}
    >
      <span className="fe-pagename">{page.name}</span>
      {children}
    </button>
  );
}
