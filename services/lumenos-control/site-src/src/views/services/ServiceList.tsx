// The grouped list (.svc-list): Presence, Display, Voice, then Other for anything unlisted.
import { GROUPS } from './messages';
import { ServiceGroup } from './ServiceGroup';
import type { ChangeFn, ServiceRow } from './types';

interface Props {
  /** null before the first successful read. */
  rows: readonly ServiceRow[] | null;
  locked: boolean;
  unchecked: boolean;
  feedback: Readonly<Record<string, string>>;
  openDetails: ReadonlySet<string>;
  onToggleDetails: (id: string, open: boolean) => void;
  onChange: ChangeFn;
}

interface Group {
  title: string;
  rows: ServiceRow[];
  note?: string;
}

function groupRows(rows: readonly ServiceRow[]): Group[] {
  const groups: Group[] = GROUPS.map((spec) => ({
    title: spec.title,
    note: spec.note,
    rows: spec.ids
      .map((id) => rows.find((row) => row.id === id))
      .filter((row): row is ServiceRow => !!row),
  }));
  const placed = new Set(groups.flatMap((group) => group.rows.map((row) => row.id)));
  const rest = rows.filter((row) => !placed.has(row.id));
  if (rest.length) groups.push({ title: 'Other', rows: rest });
  return groups.filter((group) => group.rows.length);
}

export function ServiceList({ rows, ...rowProps }: Props) {
  if (!rows) return <div className="svc-list tile-scroll" />;
  if (!rows.length) {
    return (
      <div className="svc-list tile-scroll">
        <p className="hint">No background services are registered on this build.</p>
      </div>
    );
  }
  return (
    <div className="svc-list tile-scroll">
      {groupRows(rows).map((group) => (
        <ServiceGroup
          key={group.title}
          title={group.title}
          note={group.note}
          rows={group.rows}
          allRows={rows}
          {...rowProps}
        />
      ))}
    </div>
  );
}
