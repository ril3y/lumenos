// Provides askPassword()/withPassword() and renders the one shared dialog. The dialog is created
// on first use (as before), outside #owner, so the owner area never contains a password field.
import { useCallback, useMemo, useRef, useState, type ReactNode } from 'react';
import { isRefusedPassword } from '../api/client';
import { PasswordDialog } from './PasswordDialog';
import {
  PasswordContext,
  type AskPassword,
  type PasswordApi,
  type PasswordRequest,
  type WithPassword,
} from './PasswordContext';

const REFUSED = 'Password not confirmed. Try again.';

export function PasswordProvider({ children }: { children: ReactNode }) {
  const [request, setRequest] = useState<PasswordRequest | null>(null);
  const pending = useRef<((password: string | null) => void) | null>(null);

  const askPassword = useCallback<AskPassword>(
    (next) =>
      new Promise((resolve) => {
        pending.current = resolve;
        // A fresh object each time, so the dialog reopens even for an identical prompt.
        setRequest({ problem: '', ...next });
      }),
    [],
  );

  const onDone = useCallback((password: string | null) => {
    const resolve = pending.current;
    pending.current = null;
    resolve?.(password);
  }, []);

  const withPassword = useCallback<WithPassword>(
    async (prompt, run) => {
      let problem = '';
      let retried = false;
      for (;;) {
        const password = await askPassword({ ...prompt, problem });
        if (password === null) return { ok: false, cancelled: true, retried };
        try {
          return { ok: true, value: await run(password) };
        } catch (error) {
          if (!isRefusedPassword(error)) throw error;
          retried = true;
          problem = REFUSED;
        }
      }
    },
    [askPassword],
  );

  const value = useMemo<PasswordApi>(
    () => ({ askPassword, withPassword }),
    [askPassword, withPassword],
  );

  return (
    <PasswordContext.Provider value={value}>
      {children}
      {request ? <PasswordDialog request={request} onDone={onDone} /> : null}
    </PasswordContext.Provider>
  );
}
