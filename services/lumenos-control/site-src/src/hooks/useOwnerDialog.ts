import { useLayoutEffect, type RefObject } from 'react';
import { useSession } from './useSession';

/**
 * Drives a modal <dialog> that belongs to the signed-in owner: it is shown while `open` and the
 * session is up, and closed the moment the session ends (the dialog's close event then tells the
 * owner of `open`). An open modal makes the rest of the page inert, so one left open would lock
 * the sign-in form. Returns whether it is shown; mount the content by that.
 *
 * A layout effect, so the dialog is closed before the sign-in form asks for focus.
 */
export function useOwnerDialog(dialog: RefObject<HTMLDialogElement | null>, open: boolean) {
  const { mode } = useSession();
  const shown = open && mode === 'owner';
  useLayoutEffect(() => {
    const node = dialog.current;
    if (!node) return;
    if (shown && !node.open) node.showModal();
    if (!shown && node.open) node.close();
  }, [dialog, shown]);
  return shown;
}
