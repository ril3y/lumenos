// Session lifecycle, ported from owner.js: restore on load, sign in, 401 -> sign-in screen,
// and sign-out that is only reported once the server confirms it (with Retry otherwise).
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { api, errorText, hasStatus, setCsrf, getCsrf } from '../api/client';
import type { LoginResult, OwnerState } from '../api/types';
import { useStatus } from '../hooks/useStatus';
import { SessionContext, type Listener, type Session, type SessionMode } from './SessionContext';

function useListeners() {
  const set = useRef(new Set<Listener>());
  const subscribe = useCallback((listener: Listener) => {
    set.current.add(listener);
    return () => {
      set.current.delete(listener);
    };
  }, []);
  const emit = useCallback(() => {
    for (const listener of [...set.current]) listener();
  }, []);
  return [subscribe, emit] as const;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const status = useStatus();
  const [mode, setMode] = useState<SessionMode>('checking');
  const [state, setState] = useState<OwnerState | null>(null);
  const [focusSignIn, setFocusSignIn] = useState(0);
  const [onSignedIn, emitSignedIn] = useListeners();
  const [onSignOut, emitSignOut] = useListeners();

  const refresh = useCallback(async () => {
    const next = await api<OwnerState>('/owner/state');
    setCsrf(next.csrf);
    setState(next);
    return next;
  }, []);

  const signin = useCallback(
    (message: string) => {
      setCsrf('');
      setMode('signin');
      status(message, 'error');
      setFocusSignIn((n) => n + 1);
    },
    [status],
  );

  const login = useCallback(
    async (password: string, accepted?: () => void) => {
      const result = await api<LoginResult>('/owner/login', 'POST', { password });
      accepted?.();
      setCsrf(result.csrf);
      await refresh();
      setMode('owner');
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
    emitSignOut();
    try {
      await confirmLogout(token);
    } finally {
      setCsrf('');
      setMode('signin');
    }
  }, [confirmLogout, emitSignOut]);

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
        if (hasStatus(error, 401)) status('Sign in with your Mirror password.');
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
      onSignOut,
    }),
    [mode, state, focusSignIn, refresh, login, logout, signin, onSignedIn, onSignOut],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
