// The row's note: a warning with an optional fix button or privacy link, or a quiet note.
import type { Attention } from './attention';
import type { ChangeFn, ServiceRow } from './types';

interface Props {
  row: ServiceRow;
  note: Attention;
  locked: boolean;
  onChange: ChangeFn;
}

export function ServiceAttention({ row, note, locked, onChange }: Props) {
  const { fix, link } = note;
  return (
    <p className={note.quiet ? 'svc-note' : 'svc-warning'}>
      {note.text + ' '}
      {fix ? (
        <button
          type="button"
          className="svc-link"
          disabled={locked}
          onClick={() => onChange(row, { ...fix.body }, fix.label)}
        >
          {fix.label}
        </button>
      ) : null}
      {link ? <a href={link.href}>{link.label}</a> : null}
    </p>
  );
}
