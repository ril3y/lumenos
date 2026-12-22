// A small pill label (.chip). `state` becomes data-state for state-coloured variants.
import type { ReactNode } from 'react';

interface Props {
  children: ReactNode;
  className?: string;
  state?: string;
}

export function Chip({ children, className, state }: Props) {
  return (
    <span className={className ? 'chip ' + className : 'chip'} data-state={state}>
      {children}
    </span>
  );
}
