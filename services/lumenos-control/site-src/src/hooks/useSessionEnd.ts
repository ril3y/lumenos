import { useEffect } from 'react';
import { useLatest } from './useLatest';
import { useSession } from './useSession';

/**
 * Run `callback` when the session ends: the owner presses Sign out (before the request) or any
 * request answers 401. Scrub secrets and half-typed credentials here; the owner area stays
 * mounted, so anything left in state would be back on screen after the next sign-in.
 */
export function useSessionEnd(callback: () => void): void {
  const { onSessionEnd } = useSession();
  const latest = useLatest(callback);
  useEffect(() => onSessionEnd(() => latest.current()), [onSessionEnd, latest]);
}
