// Owner session: which screen is up, the last /owner/state and the sign-in/out actions.
import { createContext } from 'react';
import type { OwnerState } from '../api/types';

/** checking: restoring an existing session (both screens hidden). */
export type SessionMode = 'checking' | 'signin' | 'owner';

export type Listener = () => void;

export interface Session {
  mode: SessionMode;
  /** The last full /owner/state, or null before the first successful read. */
  state: OwnerState | null;
  /** Bumped when the sign-in screen should focus its password field. */
  focusSignIn: number;
  /** Re-read /owner/state (updates CSRF and revision). Throws on failure. */
  refresh: () => Promise<OwnerState>;
  /**
   * Sign in with the password; on success shows the owner area and fires onSignedIn.
   * `accepted` runs as soon as the server accepts the password (the form resets there).
   */
  login: (password: string, accepted?: () => void) => Promise<void>;
  /** Sign out. Fires onSignOut first so views can scrub secrets. */
  logout: () => Promise<void>;
  /**
   * Back to the sign-in screen with an error (use for any 401). The owner area stays mounted
   * but hidden, so drafts survive and can be retried from onSignedIn.
   */
  signin: (message: string) => void;
  /** Subscribe to successful sign-ins (not session restores). Returns an unsubscribe. */
  onSignedIn: (listener: Listener) => () => void;
  /** Subscribe to the start of an explicit sign-out. Returns an unsubscribe. */
  onSignOut: (listener: Listener) => () => void;
}

export const SessionContext = createContext<Session | null>(null);
