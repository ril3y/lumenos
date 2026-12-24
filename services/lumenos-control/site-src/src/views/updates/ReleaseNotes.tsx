// Signed release notes: a title and bullet items. Plain text from the signed channel; React renders
// strings as text nodes, so "<b>" arrives as those four characters.
import type { ReleaseNotes as Notes } from './types';

export function ReleaseNotes({ notes, heading }: { notes: Notes; heading: string }) {
  return (
    <section className="upd-notes" aria-label={heading}>
      <h3>{heading}</h3>
      <p className="upd-notes-title">{notes.title}</p>
      {notes.items.length ? (
        <ul>
          {notes.items.map((item, index) => (
            <li key={index}>{item}</li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
