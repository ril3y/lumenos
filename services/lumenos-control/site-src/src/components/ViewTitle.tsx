// A view's giant lowercase title, cropped at its column edge. It stays a real heading (level 1 by
// default) whose accessible name is the full word; `peek` faintly shows the next section's name at
// the far right on wide screens (decorative, hidden from assistive tech).
import type { ReactNode } from 'react';

interface Props {
  children: ReactNode;
  id?: string;
  /** Heading level for assistive tech (1 unless the title sits inside another heading's scope). */
  level?: 1 | 2;
  peek?: string;
}

export function ViewTitle({ children, id, level = 1, peek }: Props) {
  const Heading = level === 1 ? 'h1' : 'h2';
  return (
    <div className="view-title">
      <Heading id={id} className="view-title-text">
        {children}
      </Heading>
      {peek ? (
        <span className="view-title-peek" aria-hidden="true">
          {peek}
        </span>
      ) : null}
    </div>
  );
}
