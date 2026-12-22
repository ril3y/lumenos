// One compact service row (.svc-row): name, state, sensor, note, start mode, Start/Stop,
// Details and a per-row feedback line.
import { Chip } from '../../components/Chip';
import { attention } from './attention';
import { isRunning, sensorOf, stateChip } from './messages';
import { SensorTag } from './SensorTag';
import { ServiceAttention } from './ServiceAttention';
import { ServiceControls } from './ServiceControls';
import { ServiceDetails } from './ServiceDetails';
import type { ChangeFn, ServiceRow } from './types';

interface Props {
  row: ServiceRow;
  allRows: readonly ServiceRow[];
  /** Disable every control until a fresh status is read. */
  locked: boolean;
  /** The last read failed: show "Not checked" instead of the stale state. */
  unchecked: boolean;
  feedback: string;
  detailsOpen: boolean;
  onToggleDetails: (id: string, open: boolean) => void;
  onChange: ChangeFn;
}

export function ServiceCard({
  row,
  allRows,
  locked,
  unchecked,
  feedback,
  detailsOpen,
  onToggleDetails,
  onChange,
}: Props) {
  const blocked = !!row.privacy_blocked?.length;
  const usable = row.available && !blocked && row.configured !== false;
  const sensor = sensorOf(row);
  const chip = unchecked ? { text: 'Not checked', state: 'unknown' } : stateChip(row);
  const note = attention(row, allRows);
  return (
    <article className="svc-row" data-id={row.id}>
      <div className="svc-main">
        <header>
          <h2>{row.name}</h2>
          <Chip className="svc-state" state={chip.state}>
            {chip.text}
          </Chip>
          {sensor ? <SensorTag sensor={sensor} /> : null}
        </header>
        <p className="svc-desc">{row.description}</p>
        {note ? (
          <ServiceAttention row={row} note={note} locked={locked} onChange={onChange} />
        ) : null}
      </div>
      <ServiceControls row={row} usable={usable} locked={locked} onChange={onChange} />
      <ServiceDetails
        row={row}
        allRows={allRows}
        sensor={sensor}
        restartable={usable && row.mode !== 'off' && isRunning(row)}
        locked={locked}
        open={detailsOpen}
        onToggle={(open) => onToggleDetails(row.id, open)}
        onChange={onChange}
      />
      <p className="svc-feedback" aria-live="polite">
        {feedback || null}
      </p>
    </article>
  );
}
