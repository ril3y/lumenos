// A view's one-line introduction under the section head, with its quiet actions (Refresh) at the
// right and, below, an optional status line. Used by the System sub-tabs.
import type { ReactNode } from 'react';

interface Props {
  children: ReactNode;
  actions?: ReactNode;
  className?: string;
}

export function ViewIntro({ children, actions, className }: Props) {
  return (
    <div className={className ? 'view-intro ' + className : 'view-intro'}>
      <p className="view-intro-text">{children}</p>
      {actions ? <div className="view-intro-actions">{actions}</div> : null}
    </div>
  );
}
