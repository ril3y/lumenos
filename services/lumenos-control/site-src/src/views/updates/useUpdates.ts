// State and server calls for the Updates view (ported from updates.js).
// Reads happen on show, on Refresh, on return-to-tab, and every 2 s only while an updater runs
// and the view is visible; nothing polls in the background.
import { useEffect, useRef, useState } from 'react';
import { api, errorText, hasStatus } from '../../api/client';
import { useDocumentVisibility } from '../../hooks/useDocumentVisibility';
import { useLatest } from '../../hooks/useLatest';
import { useOnShow } from '../../hooks/useOnShow';
import { useSession } from '../../hooks/useSession';
import { useStatus } from '../../hooks/useStatus';
import { useView } from '../../hooks/useView';
import type { Tone } from '../../status/StatusContext';
import { RUNNING_STATES, updateErrorMessage } from './messages';
import type { UpdateOp, UpdatesStatus } from './types';

const POLL_MS = 2000;

export interface Feedback {
  text: string;
  tone: Tone | undefined;
}

export function useUpdates() {
  const status = useStatus();
  const { signin } = useSession();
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

  // Plain functions, not memoized: timers and listeners reach them through useLatest-backed
  // hooks, and the busy/timer refs carry the state that must survive between renders.
  function isVisible(): boolean {
    return shownAndSignedIn.current && document.visibilityState === 'visible';
  }

  async function read(keepFeedback = false): Promise<void> {
    window.clearTimeout(timer.current);
    if (busy.current || !isVisible()) return;
    busy.current = true;
    try {
      const next = await api<UpdatesStatus>('/owner/updates');
      setValue(next);
      setBodyLocked(false);
      if (!keepFeedback) setFeedback({ text: '', tone: 'info' });
      if (RUNNING_STATES.includes(next.ui.state)) {
        timer.current = window.setTimeout(() => void read(), POLL_MS);
      }
    } catch (error) {
      if (hasStatus(error, 401)) {
        signin(errorText(error));
      } else {
        setFeedback({ text: updateErrorMessage(error), tone: 'error' });
        setBodyLocked(true);
      }
    } finally {
      busy.current = false;
      setRefreshLocked(false);
    }
  }

  async function request(op: UpdateOp): Promise<void> {
    if (busy.current) return;
    busy.current = true;
    window.clearTimeout(timer.current);
    setBodyLocked(true);
    setRefreshLocked(true);
    setFeedback({
      text:
        op === 'check'
          ? 'Requesting a signed-channel check…'
          : 'Requesting the latest signed UI update…',
      tone: 'info',
    });
    try {
      await api('/owner/updates/' + (op === 'check' ? 'check-now' : 'install-now'), 'POST', {});
      setFeedback({ text: 'Request accepted. Checking progress…', tone: 'info' });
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
