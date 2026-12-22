// The result line and the Refresh button. After a conflict, "Turn off <name>" buttons follow
// the text so the owner can switch off the other motion detector in one step.
import { Fragment } from 'react';
import type { ChangeFn } from './types';
import type { ServicesResult } from './useServices';

interface Props {
  result: ServicesResult;
  busy: boolean;
  refreshLocked: boolean;
  onRefresh: () => void;
  onChange: ChangeFn;
}

export function ServicesBar({ result, busy, refreshLocked, onRefresh, onChange }: Props) {
  return (
    <div className="svc-bar">
      <p className="svc-result" role="status" data-tone={result.tone}>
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
      <button
        type="button"
        className="secondary svc-refresh"
        aria-label="Refresh services"
        disabled={refreshLocked}
        onClick={onRefresh}
      >
        Refresh
      </button>
    </div>
  );
}
