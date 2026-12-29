// State and server calls for the Updates view.
// Reads happen on show, on Refresh, on return-to-tab, and every 2 s only while an update runs and
// the view is visible; nothing polls in the background. During an OS install the Mirror restarts:
// a failed read then means "reconnecting", and reads continue every 5 s until it answers.
import { useEffect, useRef, useState } from 'react';
import { api, errorText, hasStatus } from '../../api/client';
import { useDocumentVisibility } from '../../hooks/useDocumentVisibility';
import { useLatest } from '../../hooks/useLatest';
import { useOnShow } from '../../hooks/useOnShow';
import { usePassword } from '../../hooks/usePassword';
import { useSession } from '../../hooks/useSession';
import { useStatus } from '../../hooks/useStatus';
import { useView } from '../../hooks/useView';
import { useLiveStatus } from '../../hooks/useLiveStatus';
import { reconnectMessage } from './presentation';
import type { Tone } from '../../status/StatusContext';
import { expectsRestart, updateErrorMessage, updatesRunning } from './messages';
import type { UpdateOp, UpdatesStatus } from './types';

const POLL_MS = 2000;
const RECONNECT_MS = 5000;

const PATHS: Readonly<Record<UpdateOp, string>> = {
  check: '/owner/updates/check-now',
  install: '/owner/updates/install-now',
  'os-check': '/owner/updates/os/check-now',
  'os-install': '/owner/updates/os/install-now',
};

const PENDING: Readonly<Record<UpdateOp, string>> = {
  check: 'Requesting a display-software check…',
  install: 'Starting the display update…',
  'os-check': 'Requesting a system update check…',
  'os-install': 'Starting the system update…',
};

export interface Feedback {
  text: string;
  tone: Tone | undefined;
}

export function useUpdates() {
  const status = useStatus();
  const { signin } = useSession();
  const { withPassword } = usePassword();
  const { visible } = useView();
  const shownAndSignedIn = useLatest(visible);

  const [value, setValue] = useState<UpdatesStatus | null>(null);
  const [feedback, setFeedback] = useState<Feedback>({ text: '', tone: undefined });
  // Body buttons are locked while a request runs and after a failed read, until a fresh status.
  const [bodyLocked, setBodyLocked] = useState(false);
  // Refresh is locked only while a request runs; every finished read unlocks it.
  const [refreshLocked, setRefreshLocked] = useState(false);

  const busy = useRef(false);
  const timer = useRef<number | undefined>(undefined);
  const last = useRef<UpdatesStatus | null>(null);

  const live = useLiveStatus<UpdatesStatus>({
    path: '/owner/updates',
    accept: (v): v is UpdatesStatus =>
      !!v && !!(v as UpdatesStatus).ui && !!(v as UpdatesStatus).os,
    canRead: () =>
      !busy.current && (!last.current || !updatesRunning(last.current.ui, last.current.os)),
    apply: (next) => {
      last.current = next;
      setValue(next);
      setBodyLocked(false);
      if (updatesRunning(next.ui, next.os))
        timer.current = window.setTimeout(() => void read(true, true), POLL_MS);
    },
    fail: (error) => {
      setBodyLocked(true);
      if (hasStatus(error, 401)) signin(errorText(error));
      else setFeedback({ text: updateErrorMessage(error), tone: 'error' });
    },
  });

  // Plain functions, not memoized: timers and listeners reach them through useLatest-backed
  // hooks, and the busy/timer refs carry the state that must survive between renders.
  function isVisible(): boolean {
    return shownAndSignedIn.current && document.visibilityState === 'visible';
  }

  async function read(keepFeedback = false, passive = false): Promise<boolean> {
    window.clearTimeout(timer.current);
    if (busy.current || !isVisible()) return false;
    busy.current = true;
    live.cancel();
    try {
      const next = await api<UpdatesStatus>('/owner/updates', 'GET', undefined, { passive });
      last.current = next;
      setValue(next);
      setBodyLocked(false);
      if (!keepFeedback) setFeedback({ text: '', tone: 'info' });
      if (updatesRunning(next.ui, next.os)) {
        timer.current = window.setTimeout(() => void read(false, true), POLL_MS);
      }
      return true;
    } catch (error) {
      if (hasStatus(error, 401)) {
        signin(errorText(error));
      } else if (expectsRestart(last.current?.os)) {
        // The OS install restarts the Mirror: keep the last known state and reconnect.
        setFeedback({
          text: reconnectMessage(last.current?.os.progress?.phase),
          tone: 'info',
        });
        setBodyLocked(true);
        timer.current = window.setTimeout(() => void read(true, true), RECONNECT_MS);
      } else {
        setFeedback({ text: updateErrorMessage(error), tone: 'error' });
        setBodyLocked(true);
      }
      return false;
    } finally {
      busy.current = false;
      setRefreshLocked(false);
    }
  }

  async function send(op: UpdateOp, password?: string): Promise<unknown> {
    return api(PATHS[op], 'POST', password === undefined ? {} : { password });
  }

  async function request(op: UpdateOp): Promise<void> {
    if (busy.current) return;
    busy.current = true;
    live.cancel();
    window.clearTimeout(timer.current);
    setBodyLocked(true);
    setRefreshLocked(true);
    setFeedback({ text: PENDING[op], tone: 'info' });
    let cancelled = false;
    try {
      if (op === 'install' || op === 'os-install') {
        const target =
          op === 'install' ? last.current?.ui.available : (last.current?.os.available ?? undefined);
        const outcome = await withPassword(
          op === 'install'
            ? {
                why:
                  'Installs display software ' +
                  (target ?? 'from the signed channel') +
                  '. The display restarts; this page stays available. If the new version is unhealthy, the previous one is restored.',
                verb: 'Install',
              }
            : {
                why:
                  'Installs LumenOS ' +
                  (target ?? 'from the signed channel') +
                  '. The Mirror downloads it, then restarts to try it. If the new system is not healthy, it rolls back to the current one automatically. You may need to sign in again after the restart.' +
                  (last.current?.os.hardware_qualified
                    ? ''
                    : ' Hardware qualification for trial-boot writes and automatic rollback is not recorded. Install only if you can recover the Mirror with lemonshatter.'),
                verb: 'Install and restart',
              },
          (password) => send(op, password),
        );
        cancelled = !outcome.ok;
      } else {
        await send(op);
      }
      setFeedback(
        cancelled
          ? { text: 'Install cancelled. Nothing was changed.', tone: 'info' }
          : { text: 'Request accepted.', tone: 'info' },
      );
    } catch (error) {
      // As before: a 401 returns to sign-in and still reports the unconfirmed request.
      if (hasStatus(error, 401)) signin(errorText(error));
      const message = updateErrorMessage(error);
      setFeedback({ text: message, tone: 'error' });
      status(message, 'error');
    } finally {
      busy.current = false;
      await read(true);
    }
  }

  useOnShow(() => void read());

  useDocumentVisibility(() => {
    if (!isVisible()) window.clearTimeout(timer.current);
    else void read();
  });

  useEffect(() => () => window.clearTimeout(timer.current), []);

  return { value, feedback, bodyLocked, refreshLocked, read, request };
}
