import { useEffect } from 'react';
import { useLatest } from './useLatest';
import { useSession } from './useSession';

/** Run `callback` when the owner presses Sign out, before the request (scrub secrets here). */
export function useSignOut(callback: () => void): void {
  const { onSignOut } = useSession();
  const latest = useLatest(callback);
  useEffect(() => onSignOut(() => latest.current()), [onSignOut, latest]);
}
