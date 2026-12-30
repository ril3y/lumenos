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
  const [stale, setStale] = useState(false);
  const running = useRef(false);
  const generation = useRef(0);

  const fail = useCallback(
    (error: unknown) => {
      if (hasStatus(error, 401) && !errorCode(error)?.endsWith('_password_required'))
        signin(sshErrorMessage(error));
      else status(sshErrorMessage(error), 'error');
    },
    [signin, status],
  );

  /**
   * Runs one request at a time, including the re-read after a failed change, so nothing can be
   * changed on a list the Mirror has not just confirmed. A reply is applied only by the request
   * that is current (fence); until a list is confirmed it is `stale` and changes are disabled.
   */
  const exclusive = useCallback(
    async (work: () => Promise<unknown>, done?: string): Promise<boolean> => {
      if (running.current) return false;
      running.current = true;
      const mine = ++generation.current;
      const apply = (next: SshState) => {
        if (generation.current !== mine) return;
        setValue(next);
        setStale(false);
      };
      setBusy(true);
      try {
        let reply: unknown;
        try {
          reply = await work();
          if (reply !== null && !isSshState(reply))
            throw new Error('The SSH key reply was incomplete. Refresh.');
        } catch (error) {
          fail(error);
          setStale(true);
          if (done) {
            // A refused or unconfirmed change may still have reached the Mirror: confirm what is
            // there now before allowing another change. If this read fails too, the list stays
            // stale and only Refresh is offered.
            try {
              const next = await api('/owner/ssh');
              if (isSshState(next)) apply(next);
            } catch {
              // The refusal is already on screen.
            }
          }
          return false;
        }
        if (reply === null) {
          status('Cancelled. Nothing was changed.');
          return false;
        }
        const next = reply as SshState;
        apply(next);
        if (done)
          status(
            done + (next.audit_recorded === false ? UNRECORDED : ''),
            next.audit_recorded === false ? 'error' : undefined,
          );
        return true;
      } finally {
        running.current = false;
        setBusy(false);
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

  return { value, busy, stale, read, add, remove };
}
