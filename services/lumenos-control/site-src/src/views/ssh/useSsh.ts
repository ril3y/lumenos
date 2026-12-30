// State and server calls for the SSH access view. Reads when the view is shown (no polling); each
// change asks for the password, then shows the state the Mirror returns.
import { useCallback, useRef, useState } from 'react';
import { api, errorCode, hasStatus } from '../../api/client';
import { useOnShow } from '../../hooks/useOnShow';
import { usePassword } from '../../hooks/usePassword';
import { useSession } from '../../hooks/useSession';
import { useStatus } from '../../hooks/useStatus';
import { UNRECORDED, addReason, keyName, removeReason, sshErrorMessage } from './messages';
import { isSshState, type SshKey, type SshState } from './types';

export function useSsh() {
  const status = useStatus();
  const { signin } = useSession();
  const { withPassword } = usePassword();
  const [value, setValue] = useState<SshState | null>(null);
  const [busy, setBusy] = useState(false);
  const running = useRef(false);

  const fail = useCallback(
    (error: unknown) => {
      if (hasStatus(error, 401) && !errorCode(error)?.endsWith('_password_required'))
        signin(sshErrorMessage(error));
      else status(sshErrorMessage(error), 'error');
    },
    [signin, status],
  );

  /** Runs one request at a time; shows the state it returns. */
  const exclusive = useCallback(
    async (work: () => Promise<unknown>, done?: string): Promise<boolean> => {
      if (running.current) return false;
      running.current = true;
      setBusy(true);
      let failed = false;
      try {
        const reply = await work();
        if (reply === null) {
          status('Cancelled. Nothing was changed.');
          return false;
        }
        if (!isSshState(reply)) throw new Error('The SSH key reply was incomplete. Refresh.');
        setValue(reply);
        if (done)
          status(
            done + (reply.audit_recorded === false ? UNRECORDED : ''),
            reply.audit_recorded === false ? 'error' : undefined,
          );
        return true;
      } catch (error) {
        fail(error);
        failed = true;
        return false;
      } finally {
        running.current = false;
        setBusy(false);
        // A refused or unconfirmed change may still have reached the Mirror: show what is there now.
        if (failed && done)
          void api('/owner/ssh').then(
            (next) => {
              if (isSshState(next)) setValue(next);
            },
            () => undefined, // the refusal is already on screen; Refresh retries
          );
      }
    },
    [fail, status],
  );

  const read = useCallback(() => exclusive(() => api('/owner/ssh')), [exclusive]);
  useOnShow(() => void read());

  /** Adds a key. Resolves true when the Mirror confirmed it. */
  const add = (key: string, name: string) =>
    exclusive(async () => {
      const outcome = await withPassword({ why: addReason(name), verb: 'Add key' }, (password) =>
        api('/owner/ssh/keys', 'POST', { key, password }),
      );
      return outcome.ok ? outcome.value : null;
    }, 'Key added. It can log in now.');

  const remove = (key: SshKey, last: boolean, otherLines: number) =>
    exclusive(async () => {
      const outcome = await withPassword(
        { why: removeReason(keyName(key), last, otherLines), verb: 'Remove key', danger: true },
        (password) =>
          api('/owner/ssh/keys/remove', 'POST', {
            fingerprint: key.fingerprint,
            password,
            confirm_last: last,
          }),
      );
      return outcome.ok ? outcome.value : null;
    }, 'Key removed.');

  return { value, busy, read, add, remove };
}
