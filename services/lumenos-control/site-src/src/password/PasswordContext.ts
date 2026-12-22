// One password dialog for every change that needs the Mirror password; there are no inline
// password fields outside the sign-in form.
import { createContext } from 'react';

export interface PasswordPrompt {
  /** Why the password is needed, shown under the title. */
  why?: string;
  /** Label of the confirm button. Default "Confirm". */
  verb?: string;
  /** Style the confirm button as destructive. */
  danger?: boolean;
}

export interface PasswordRequest extends PasswordPrompt {
  /** Shown in the danger colour, e.g. after a refused attempt. */
  problem?: string;
}

/** Opens the dialog; resolves with the typed password, or null on Cancel/Escape/empty. */
export type AskPassword = (request: PasswordRequest) => Promise<string | null>;

export type PasswordOutcome<T> =
  | { ok: true; value: T }
  /** `retried`: at least one attempt was sent and refused before the owner cancelled. */
  | { ok: false; cancelled: true; retried: boolean };

/**
 * Ask for the password and call `run(password)`. A refused password (login_failed or any
 * *_password_required) reopens the dialog with "Password not confirmed. Try again."; any other
 * error is thrown. Cancel/Escape resolves { cancelled, retried } and sends nothing more.
 */
export type WithPassword = <T>(
  prompt: PasswordPrompt,
  run: (password: string) => Promise<T>,
) => Promise<PasswordOutcome<T>>;

export interface PasswordApi {
  askPassword: AskPassword;
  withPassword: WithPassword;
}

export const PasswordContext = createContext<PasswordApi | null>(null);
