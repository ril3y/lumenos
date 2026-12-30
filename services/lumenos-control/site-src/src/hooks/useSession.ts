import { useContext } from 'react';
import { SessionContext, type Session } from '../session/SessionContext';

/** The owner session (mode, state, refresh, login, logout, signin, onSignedIn, onSessionEnd). */
export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error('useSession must be used inside <SessionProvider>');
  return session;
}
