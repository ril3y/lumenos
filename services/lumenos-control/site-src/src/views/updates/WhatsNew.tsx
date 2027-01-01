// After a system update: one line with the release's title, and its notes in a sheet. The notes
// are the signed release notes as written; an item that names a page of this site gets a link.
import { useState } from 'react';
import { Sheet } from '../../components/Sheet';
import type { ReleaseNotes } from './types';
import { featureLink } from './whatsNew';

export function WhatsNew({ notes, version }: { notes: ReleaseNotes; version: string | null }) {
  const [open, setOpen] = useState(false);
  const heading = 'What’s new in ' + (version ?? 'this version');
  return (
    <div className="upd-whatsnew">
      <p className="upd-meta">
        <span className="upd-whatsnew-label">What’s new: </span>
        {notes.title}
      </p>
      {notes.items.length ? (
        <button type="button" className="upd-whatsnew-more" onClick={() => setOpen(true)}>
          {notes.items.length === 1 ? 'See the change' : 'See ' + notes.items.length + ' changes'}
        </button>
      ) : null}
      {/* Mounted only while open: a tile holds one closed sheet (Details), not two. */}
      {open ? (
        <Sheet open={open} title={heading} onClose={() => setOpen(false)}>
          <div className="upd-sheet">
            <section className="upd-notes" aria-label={heading}>
              <p className="upd-notes-title">{notes.title}</p>
              <ul>
                {notes.items.map((item, index) => {
                  const link = featureLink(item);
                  return (
                    <li key={index}>
                      {item}
                      {link ? (
                        <>
                          {' '}
                          <a
                            className="upd-whatsnew-link"
                            href={link.hash}
                            onClick={() => setOpen(false)}
                          >
                            {link.label}
                          </a>
                        </>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            </section>
          </div>
        </Sheet>
      ) : null}
    </div>
  );
}
