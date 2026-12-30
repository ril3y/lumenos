// One purpose group as a tile: its lowercase title, an optional note and its compact rows.
import { Tile } from '../../components/Tile';
import { ServiceCard } from './ServiceCard';
import type { ChangeFn, ServiceRow } from './types';

interface Props {
  title: string;
  note?: string;
  rows: readonly ServiceRow[];
  /** Every registered row, for conflict names and the "in use" note. */
  allRows: readonly ServiceRow[];
  locked: boolean;
  unchecked: boolean;
  feedback: Readonly<Record<string, string>>;
  openDetails: ReadonlySet<string>;
  onToggleDetails: (id: string, open: boolean) => void;
  onChange: ChangeFn;
}

export function ServiceGroup({ title, note, rows, feedback, openDetails, ...rest }: Props) {
  return (
    <Tile
      title={title}
      titleId={'svc-group-' + title.toLowerCase()}
      className={rows.length > 1 ? 'svc-group svc-group-tall' : 'svc-group'}
    >
      {note ? <p className="hint svc-group-note">{note}</p> : null}
      <div className="svc-box">
        {rows.map((row) => (
          <ServiceCard
            key={row.id}
            row={row}
            feedback={feedback[row.id] ?? ''}
            detailsOpen={openDetails.has(row.id)}
            {...rest}
          />
        ))}
      </div>
    </Tile>
  );
}
