// The phone bar's More sheet: the sections that are not on the bar, plus Sign out. A modal
// <dialog> keeps focus inside while open, and Esc, the close button or a tap outside closes it.
import { useEffect, useRef } from 'react';
import { Icon } from '../components/Icon';
import { useSession } from '../hooks/useSession';
import type { SectionId } from './routes';
import { SectionLink } from './SectionLink';
import { PHONE_BAR, SECTIONS } from './sections';

interface Props {
  open: boolean;
  current: SectionId;
  onClose: () => void;
  onNavigate: (hash: string) => void;
}

const REST = SECTIONS.filter((section) => !PHONE_BAR.includes(section.id));

export function MoreSheet({ open, current, onClose, onNavigate }: Props) {
  const { logout } = useSession();
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const node = dialog.current;
    if (!node) return;
    if (open && !node.open) node.showModal();
    if (!open && node.open) node.close();
  }, [open]);

  const navigate = (hash: string) => {
    onClose();
    onNavigate(hash);
  };

  return (
    <dialog
      ref={dialog}
      className="sheet"
      aria-labelledby="more-title"
      onClose={onClose}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="sheet-head">
        <h2 id="more-title">More</h2>
        <button type="button" className="ghost" aria-label="Close" onClick={onClose}>
          <Icon name="back" />
        </button>
      </div>
      <nav aria-label="More sections">
        {REST.map((section) => (
          <SectionLink key={section.id} section={section} current={current} onNavigate={navigate} />
        ))}
      </nav>
      <button
        type="button"
        className="ghost sheet-out"
        onClick={() => {
          onClose();
          void logout();
        }}
      >
        <Icon name="out" />
        Sign out
      </button>
    </dialog>
  );
}
