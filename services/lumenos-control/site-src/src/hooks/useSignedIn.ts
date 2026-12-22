import { useEffect } from 'react';
import { useLatest } from './useLatest';
import { useSession } from './useSession';

/** Run `callback` after every successful sign-in (e.g. retry work that hit a 401). */
export function useSignedIn(callback: () => void): void {
  const { onSignedIn } = useSession();
  const latest = useLatest(callback);
  useEffect(() => onSignedIn(() => latest.current()), [onSignedIn, latest]);
}
