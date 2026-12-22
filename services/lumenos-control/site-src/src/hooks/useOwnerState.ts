import type { OwnerState } from '../api/types';
import { useSession } from './useSession';

/**
 * The last full /owner/state. Views render inside the owner shell, which only mounts once a
 * state exists, so this never returns null there.
 */
export function useOwnerState(): OwnerState {
  const { state } = useSession();
  if (!state) throw new Error('useOwnerState used before the first /owner/state');
  return state;
}
