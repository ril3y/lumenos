// The row's Details disclosure: boot and switch state, uses, conflicts, and Restart.
import { bootLabel, isRunning } from './messages';
import type { ChangeFn, Sensor, ServiceRow } from './types';

interface Props {
  row: ServiceRow;
  allRows: readonly ServiceRow[];
  sensor: Sensor | null;
  /** Restart is enabled (usable, not Off and running). */
  restartable: boolean;
  locked: boolean;
  open: boolean;
  onToggle: (open: boolean) => void;
  onChange: ChangeFn;
}

function conflictNames(row: ServiceRow, allRows: readonly ServiceRow[]): string {
  const names = allRows.filter((x) => row.conflicts.includes(x.id)).map((x) => x.name);
  return names.join(', ') || row.conflicts.join(', ');
}

export function ServiceDetails(props: Props) {
  const { row, allRows, sensor, restartable, locked, open, onToggle, onChange } = props;
  const running = isRunning(row);
  const switchedOn = !row.available ? 'Not confirmed' : row.requires_ok ? 'Yes' : 'No';
  return (
    <details
      className="svc-more"
      open={open}
      onToggle={(event) => onToggle(event.currentTarget.open)}
    >
      <summary>Details</summary>
      <dl>
        <dt>Starts at boot</dt>
        <dd>{bootLabel(row.enabled)}</dd>
        <dt>Switched on here</dt>
        <dd>{switchedOn}</dd>
        {row.since && running ? (
          <>
            <dt>Running since</dt>
            <dd>{row.since}</dd>
          </>
        ) : null}
        {row.uses.length ? (
          <>
            <dt>Uses</dt>
            <dd>{row.uses.join(', ')}</dd>
          </>
        ) : null}
        {row.conflicts.length ? (
          <>
            <dt>Can’t run with</dt>
            <dd>{conflictNames(row, allRows)}</dd>
          </>
        ) : null}
      </dl>
      {sensor ? (
        <p className="hint">
          {'Turning it on asks for your Mirror password. Stopping it does not stop other users of the ' +
            sensor +
            '.'}
        </p>
      ) : null}
      {running ? (
        <button
          type="button"
          className="secondary"
          disabled={locked || !restartable}
          onClick={() => onChange(row, { action: 'restart' }, 'Restart')}
        >
          Restart
        </button>
      ) : null}
    </details>
  );
}
