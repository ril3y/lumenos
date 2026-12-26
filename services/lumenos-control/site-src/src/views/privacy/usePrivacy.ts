// State and server calls for the Camera & microphone view (ported from privacy.js).
// Visible status refreshes are passive. One manual operation runs at a time: while a read runs the
// card controls are disabled; while a change runs every control, Refresh included, is disabled.
import { useRef, useState } from 'react';
import { api, errorText, hasStatus } from '../../api/client';
import { useOnShow } from '../../hooks/useOnShow';
import { usePassword } from '../../hooks/usePassword';
import { useSession } from '../../hooks/useSession';
import { useStatus } from '../../hooks/useStatus';
import { useLiveStatus } from '../../hooks/useLiveStatus';
import type { Tone } from '../../status/StatusContext';
import { privacyErrorMessage } from './messages';
import { isPrivacyState, type PrivacyState } from './types';

const UNCONFIRMED = 'Status not confirmed. Controls stay unavailable until Refresh succeeds.';
const CANCELLED = 'Change cancelled. Nothing was changed.';
const CONFIRMED = 'Change confirmed.';
const NOT_REFRESHED = ' Status could not be refreshed. Refresh before another change.';

/** A POST body for /owner/privacy/*. `allowed: true` needs the Mirror password. */
export interface PrivacyChange {
  allowed?: boolean;
  percent?: number;
}

export interface PrivacyResult {
  text: string;
  tone: Tone | undefined;
}

export function usePrivacy() {
  const status = useStatus();
  const { signin } = useSession();
  const { withPassword } = usePassword();

  const [value, setValue] = useState<PrivacyState | null>(null);
  // Bumped on every confirmed state so the cards rebuild (and the gain draft resets), as the old
  // render() replaced the whole list.
  const [generation, setGeneration] = useState(0);
  const [listLocked, setListLocked] = useState(false);
  const [refreshLocked, setRefreshLocked] = useState(false);
  const [ariaBusy, setAriaBusy] = useState(false);
  const [result, setResult] = useState<PrivacyResult>({ text: '', tone: undefined });
  const [checked, setChecked] = useState('');
  const [confirmed, setConfirmed] = useState(false);

  const busy = useRef(false);

  const live = useLiveStatus<PrivacyState>({
    path: '/owner/privacy',
    accept: isPrivacyState,
    canRead: () => !busy.current,
    apply: (next) => {
      setValue(next);
      setConfirmed(true);
      setListLocked(false);
      setChecked('Checked ' + new Date().toLocaleTimeString() + '.');
    },
    fail: (error) => {
      setConfirmed(false);
      setListLocked(true);
      setChecked(UNCONFIRMED);
      if (hasStatus(error, 401)) signin(errorText(error));
      else report(privacyErrorMessage(error), true);
    },
  });

  /** Shows text in the view's result line and in the status toast. */
  function report(text: string, bad = false): void {
    const tone: Tone = bad ? 'error' : 'info';
    setResult({ text, tone });
    status(text, tone);
  }

  /** Shows a confirmed state and unlocks every control. */
  function render(next: PrivacyState): void {
    setConfirmed(true);
    setValue(next);
    setGeneration((g) => g + 1);
    setListLocked(false);
    setRefreshLocked(false);
    setChecked('Checked ' + new Date().toLocaleTimeString() + '. Refresh to check again.');
  }

  /** Re-reads the state. Resolves false if busy or the read failed. */
  async function read(): Promise<boolean> {
    if (busy.current) return false;
    busy.current = true;
    live.cancel();
    setAriaBusy(true);
    setListLocked(true);
    try {
      const next = await api<unknown>('/owner/privacy');
      if (!isPrivacyState(next)) throw new Error('The privacy status reply was incomplete.');
      render(next);
      return true;
    } catch (error) {
      setConfirmed(false);
      setChecked(UNCONFIRMED);
      if (hasStatus(error, 401)) {
        signin(errorText(error));
      } else {
        const message = privacyErrorMessage(error);
        report(
          /Refresh/.test(message) ? message : message + ' Refresh to check the actual state.',
          true,
        );
      }
      return false;
    } finally {
      busy.current = false;
      setAriaBusy(false);
      setRefreshLocked(false);
    }
  }

  /** Sends one change, asking for the password first when it allows access. */
  async function change(path: string, body: PrivacyChange): Promise<void> {
    if (busy.current) return;
    let error: unknown;
    let confirmed: PrivacyState | undefined;

    const run = async (password?: string): Promise<unknown> => {
      busy.current = true;
      live.cancel();
      setListLocked(true);
      setRefreshLocked(true);
      setAriaBusy(true);
      report(
        body.allowed === false
          ? 'Blocking access and stopping registered consumers…'
          : 'Applying change…',
      );
      try {
        return await api(path, 'POST', password ? { ...body, password } : body);
      } finally {
        busy.current = false;
        setAriaBusy(false);
      }
    };

    try {
      let reply: unknown;
      if (body.allowed) {
        const sensor = path.split('/').pop() ?? '';
        const outcome = await withPassword(
          {
            why:
              'Services you turn on will be able to use the ' +
              sensor +
              '. Nothing starts until you choose it in Services.',
            verb: 'Allow ' + sensor,
          },
          run,
        );
        if (!outcome.ok) {
          // A refused attempt locked the controls: re-read before saying nothing changed.
          if (outcome.retried && (await read())) report(CANCELLED);
          return;
        }
        reply = outcome.value;
      } else {
        reply = await run();
      }
      if (isPrivacyState(reply)) confirmed = reply;
    } catch (caught) {
      error = caught;
      const code = (caught as { code?: string }).code;
      if (
        hasStatus(caught, 401) &&
        code !== 'privacy_password_required' &&
        code !== 'login_failed'
      ) {
        signin(errorText(caught));
      }
    }

    let fresh = true;
    if (confirmed) render(confirmed);
    else fresh = await read();
    const outcome = error ? privacyErrorMessage(error) : CONFIRMED;
    if (!fresh) {
      report(outcome + NOT_REFRESHED, true);
      return;
    }
    report(outcome, !!error);
  }

  // The old mount(): every show of this view re-reads the state.
  useOnShow(() => void read());

  return {
    value,
    confirmed,
    generation,
    listLocked,
    refreshLocked,
    ariaBusy,
    result,
    checked,
    read,
    change,
  };
}
