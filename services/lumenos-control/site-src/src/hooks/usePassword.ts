import { useContext } from 'react';
import { PasswordContext, type PasswordApi } from '../password/PasswordContext';

/** { askPassword, withPassword } for the shared password dialog. Stable identities. */
export function usePassword(): PasswordApi {
  const value = useContext(PasswordContext);
  if (!value) throw new Error('usePassword must be used inside <PasswordProvider>');
  return value;
}
