// One row of a <dl className="facts">: label and value ("Not available" when missing).
import type { ReactNode } from 'react';

export function Fact({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{value ?? 'Not available'}</dd>
    </div>
  );
}
