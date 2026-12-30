// A modal sheet: slides up from the bottom on phones and in from the right on laptops. Its
// content is only mounted while open, so what sits behind a sheet is not on the page until the
// owner asks for it; `keepMounted` keeps a form's unsaved draft across closing and reopening. Esc, the close button or a tap outside closes it, and the browser returns
// focus to the control that opened it.
import { useEffect, useId, useRef, type ReactNode } from 'react';
import { Icon } from './Icon';

interface Props {
  open: boolean;
  title: string;
  onClose: () => void;
  className?: string;
  keepMounted?: boolean;
  children: ReactNode;
}

export function Sheet({ open, title, onClose, className, keepMounted, children }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const node = dialog.current;
    if (!node) return;
    if (open && !node.open) node.showModal();
    if (!open && node.open) node.close();
  }, [open]);

  return (
    <dialog
      ref={dialog}
      className={className ? 'sheet side-sheet ' + className : 'sheet side-sheet'}
      aria-labelledby={titleId}
      onClose={onClose}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      {open || keepMounted ? (
        <>
          <div className="sheet-head">
            <h2 id={titleId}>{title}</h2>
            <button type="button" className="ghost" aria-label="Close" onClick={onClose}>
              <Icon name="back" />
            </button>
          </div>
          <div className="sheet-body">{children}</div>
        </>
      ) : null}
    </dialog>
  );
}
