// The result line. After a conflict, "Turn off <name>" buttons follow the text so the owner can
// switch off the other motion detector in one step. (Refresh sits in the view's introduction.)
import { Fragment } from 'react';
import type { ChangeFn } from './types';
import type { ServicesResult } from './useServices';

interface Props {
  result: ServicesResult;
  busy: boolean;
  onChange: ChangeFn;
}

export function ServicesBar({ result, busy, onChange }: Props) {
  return (
    <p className="view-result svc-result" role="status" data-tone={result.tone}>
      {result.text || null}
      {result.fixes.map((other) => (
        <Fragment key={other.id}>
          {' '}
          <button
            type="button"
            className="svc-link"
            disabled={busy}
            onClick={() => onChange(other, { mode: 'off' }, 'Turn off')}
          >
            {'Turn off ' + other.name}
          </button>
        </Fragment>
      ))}
    </p>
  );
}
