// The shared <dialog class="pw-confirm">. Each new `request` (a new object per ask) opens it
// modally with an empty, focused field; closing reports the typed password or null. When the
// session ends it closes as a cancel, and what was typed is dropped.
import { useLayoutEffect, useRef } from 'react';
import { useSessionEnd } from '../hooks/useSessionEnd';
import type { PasswordRequest } from './PasswordContext';

interface Props {
  request: PasswordRequest;
  /** Called once per close: the password on confirm, null on Cancel/Escape. */
  onDone: (password: string | null) => void;
}

export function PasswordDialog({ request, onDone }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);

  useLayoutEffect(() => {
    const box = dialog.current;
    const field = input.current;
    if (!box || !field) return;
    field.value = '';
    box.returnValue = '';
    if (!box.open) box.showModal();
    field.focus();
  }, [request]);

  useSessionEnd(() => {
    if (dialog.current?.open) dialog.current.close('cancel');
  });

  const onClose = () => {
    const field = input.current;
    const typed = field?.value ?? '';
    const value = dialog.current?.returnValue === 'ok' && typed ? typed : null;
    if (field) field.value = '';
    onDone(value);
  };

  return (
    <dialog
      ref={dialog}
      className="pw-confirm"
      aria-labelledby="pw-confirm-title"
      onCancel={() => {
        // Escape: make sure the close is read as a cancel, never as a confirm.
        if (dialog.current) dialog.current.returnValue = 'cancel';
      }}
      onClose={onClose}
    >
      <form method="dialog">
        <h2 id="pw-confirm-title">Confirm with your Mirror password</h2>
        <p className="pw-why">{request.why || null}</p>
        <p className="pw-problem">{request.problem || null}</p>
        <label className="field">
          Mirror password
          <input
            ref={input}
            type="password"
            autoComplete="current-password"
            maxLength={256}
            required
          />
        </label>
        <div className="actions">
          <button type="submit" value="ok" className={request.danger ? 'danger' : 'primary'}>
            {request.verb || 'Confirm'}
          </button>
          <button
            type="button"
            className="secondary"
            onClick={() => dialog.current?.close('cancel')}
          >
            Cancel
          </button>
        </div>
      </form>
    </dialog>
  );
}
