// The sign-in form: the only inline password field on the site.
import { useEffect, useRef, type FormEvent } from 'react';
import { Icon } from '../components/Icon';
import { useAction } from '../hooks/useAction';
import { useSession } from '../hooks/useSession';

export function SignIn() {
  const { mode, login, focusSignIn } = useSession();
  const { busy, run } = useAction();
  const form = useRef<HTMLFormElement>(null);
  const password = useRef<HTMLInputElement>(null);

  // signin(message) after a 401 asks for the password field to be focused.
  useEffect(() => {
    if (focusSignIn > 0 && mode === 'signin') password.current?.focus();
  }, [focusSignIn, mode]);

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = password.current?.value ?? '';
    void run(() => login(value, () => form.current?.reset()), 'Signed in.');
  };

  return (
    <form id="login" ref={form} className="signin" hidden={mode !== 'signin'} onSubmit={onSubmit}>
      <div className="signin-mark">
        <Icon name="mirror" />
        <span>LumenOS</span>
      </div>
      <h1>Sign in to your Mirror</h1>
      <p className="lede">
        Use the password you set in lemonshatter. There is no default password. Check this
        site&apos;s certificate fingerprint before you sign in for the first time.
      </p>
      <label className="field">
        Mirror password
        <input
          ref={password}
          name="password"
          type="password"
          autoComplete="current-password"
          required
          maxLength={256}
        />
      </label>
      <button className="primary wide" disabled={busy}>
        Sign in
      </button>
    </form>
  );
}
