import { useCallback, useState } from 'react';
import { errorText } from '../api/client';
import { useStatus } from './useStatus';

/**
 * The old owner.js action(form, fn, done): while `fn` runs, `busy` is true (disable the form's
 * button with it) and the status reads "Working…". Then the status shows `done`, or
 * "Cancelled. Nothing was changed." when fn resolves false, or the error text.
 */
export function useAction() {
  const status = useStatus();
  const [busy, setBusy] = useState(false);
  const run = useCallback(
    async (fn: () => Promise<unknown>, done = 'Saved.') => {
      setBusy(true);
      status('Working…');
      try {
        const result = await fn();
        status(result === false ? 'Cancelled. Nothing was changed.' : done);
      } catch (error) {
        status(errorText(error), 'error');
      } finally {
        setBusy(false);
      }
    },
    [status],
  );
  return { busy, run };
}
