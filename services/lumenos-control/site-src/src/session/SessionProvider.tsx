// Session lifecycle, ported from owner.js: restore on load, sign in, 401 -> sign-in screen,
// and sign-out that is only reported once the server confirms it (with Retry otherwise).
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import { api, errorText, hasStatus, setCsrf, getCsrf } from '../api/client';
import type { LoginResult, OwnerState } from '../api/types';
import { useListeners } from '../hooks/useListeners';
import { useStatus } from '../hooks/useStatus';
import { loadFlight } from '../views/updates/flightStore';
import { signInNotice } from '../views/updates/restart';
import { SessionContext, type Session, type SessionMode } from './SessionContext';

export function SessionProvider({ children }: { children: ReactNode }) {
  const status = useStatus();
  const [mode, setMode] = useState<SessionMode>('checking');
  const [state, setState] = useState<OwnerState | null>(null);
  const [focusSignIn, setFocusSignIn] = useState(0);
  const [onSignedIn, emitSignedIn] = useListeners();
  const [onSessionEnd, emitSessionEnd] = useListeners();

  const refresh = useCallback(async () => {
    const next = await api<OwnerState>('/owner/state');
    setCsrf(next.csrf);
    setState(next);
    return next;
  }, []);

  const signin = useCallback(
    (message: string) => {
      // With the mode change, in one render: secrets leave the page as the owner area hides.
      emitSessionEnd();
      setCsrf('');
      setMode('signin');
      // A session lost to the restart of an update is expected: say that, not an error.
      const notice = signInNotice(loadFlight(), Date.now());
      if (notice) status(notice, 'notice');
      else status(message, 'error');
      setFocusSignIn((n) => n + 1);
    },
    [status, emitSessionEnd],
  );

  const login = useCallback(
    async (password: string, accepted?: () => void) => {
      const result = await api<LoginResult>('/owner/login', 'POST', { password });
      accepted?.();
      setCsrf(result.csrf);
      await refresh();
      // Put the owner area on screen before the listeners run, so the views they show (and
      // their reads) see themselves visible.
      flushSync(() => setMode('owner'));
      emitSignedIn();
    },
    [refresh, emitSignedIn],
  );

  // Retry re-sends with the token of the session being signed out, then forgets it again.
  const confirmLogout = useCallback(
    async function send(token: string): Promise<void> {
      try {
        await api('/owner/logout', 'POST', {});
        status('Signed out.');
      } catch (error) {
        if (hasStatus(error, 401)) {
          status('Signed out.');
          return;
        }
        const retry = async () => {
          setCsrf(token);
          try {
            await send(token);
          } finally {
            setCsrf('');
          }
        };
        status('Sign-out not confirmed.', 'error', { label: 'Retry', onClick: () => void retry() });
      }
    },
    [status],
  );

  const logout = useCallback(async () => {
    const token = getCsrf();
    emitSessionEnd();
    try {
      await confirmLogout(token);
    } finally {
      setCsrf('');
      setMode('signin');
    }
  }, [confirmLogout, emitSessionEnd]);

  // Restore an existing session once on load.
  const restored = useRef(false);
  useEffect(() => {
    if (restored.current) return;
    restored.current = true;
    status('Checking your existing session…');
    refresh().then(
      () => {
        setMode('owner');
        status('');
      },
      (error: unknown) => {
        setCsrf('');
        setMode('signin');
        const notice = signInNotice(loadFlight(), Date.now());
        if (hasStatus(error, 401) && notice) status(notice, 'notice');
        else if (hasStatus(error, 401)) status('Sign in with your Mirror password.');
        else status(errorText(error), 'error');
      },
    );
  }, [refresh, status]);

  const value = useMemo<Session>(
    () => ({
      mode,
      state,
      focusSignIn,
      refresh,
      login,
      logout,
      signin,
      onSignedIn,
      onSessionEnd,
    }),
    [mode, state, focusSignIn, refresh, login, logout, signin, onSignedIn, onSessionEnd],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
