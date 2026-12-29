// Signed release notes: a title and bullet items. Plain text from the signed channel; React renders
// strings as text nodes, so "<b>" arrives as those four characters.
import type { ReleaseNotes as Notes } from './types';

export function ReleaseNotes({ notes, heading }: { notes: Notes; heading: string }) {
  return (
    <details className="upd-notes" aria-label={heading}>
      <summary>
        {heading}: {notes.title}
      </summary>
      {notes.items.length ? (
        <ul>
          {notes.items.map((item, index) => (
            <li key={index}>{item}</li>
          ))}
        </ul>
      ) : null}
    </details>
  );
}
