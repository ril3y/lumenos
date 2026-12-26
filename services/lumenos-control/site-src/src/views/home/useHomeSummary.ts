// Home's view of the Mirror (ported from owner.js renderHome/refreshHome).
// Visible, passive refreshes keep the summary current without extending the idle session.
// Partial replies stay here so they never reset the Display form's edits.
import { useRef, useState } from 'react';
import { api, errorText, hasStatus } from '../../api/client';
import type { FaceSummary, OwnerState } from '../../api/types';
import { useDocumentVisibility } from '../../hooks/useDocumentVisibility';
import { useLatest } from '../../hooks/useLatest';
import { useOnShow } from '../../hooks/useOnShow';
import { useOwnerState } from '../../hooks/useOwnerState';
import { useSession } from '../../hooks/useSession';
import { useView } from '../../hooks/useView';
import { useLiveStatus } from '../../hooks/useLiveStatus';

export interface HomeSummary {
  face: FaceSummary;
  keyCount: number;
  /** "Checked 14:03:22", or the could-not-check text after a failed read. */
  checked: string;
  stale: boolean;
}

/** The local wall-clock time, 24-hour with seconds. */
function clockTime(): string {
  return new Date().toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
}

function checkedNow(state: Pick<OwnerState, 'face' | 'keys'>): HomeSummary {
  return {
    face: state.face || {},
    keyCount: state.keys.length,
    checked: 'Checked ' + clockTime(),
    stale: false,
  };
}

/** A failed read keeps the last check time, as "Last checked …", when there is one. */
function couldNotCheck(previous: HomeSummary): HomeSummary {
  const last = previous.checked.startsWith('Checked ')
    ? 'Could not check the Mirror. Last c' + previous.checked.slice(1)
    : 'Could not check the Mirror';
  return { ...previous, checked: last + '.', stale: true };
}

export function useHomeSummary() {
  const state = useOwnerState();
  const { signin } = useSession();
  const { visible, active } = useView();
  const isVisible = useLatest(visible);
  const isActive = useLatest(active);

  const [summary, setSummary] = useState(() => checkedNow(state));
  const [renderedFrom, setRenderedFrom] = useState(state);
  const [busy, setBusy] = useState(false);
  const reading = useRef(false);

  // A new full state renders Home again (adjusting state while rendering, not in an effect).
  if (renderedFrom !== state) {
    setRenderedFrom(state);
    setSummary(checkedNow(state));
  }

  const live = useLiveStatus<OwnerState>({
    path: '/owner/state',
    accept: (v): v is OwnerState =>
      !!v && Array.isArray((v as OwnerState).keys) && !!(v as OwnerState).face,
    canRead: () => !reading.current,
    apply: (next) => setSummary(checkedNow(next)),
    fail: (e) => {
      if (hasStatus(e, 401)) signin(errorText(e));
      else setSummary(couldNotCheck);
    },
  });

  async function refresh(): Promise<void> {
    if (!isVisible.current || reading.current) return;
    reading.current = true;
    live.cancel();
    setBusy(true);
    try {
      const next = await api<OwnerState>('/owner/state');
      setSummary(checkedNow(next));
    } catch (error) {
      if (hasStatus(error, 401)) signin(errorText(error));
      else setSummary(couldNotCheck);
    } finally {
      reading.current = false;
      setBusy(false);
    }
  }

  useOnShow(({ wasHidden }) => {
    if (wasHidden) void refresh();
  });

  useDocumentVisibility((tabVisible) => {
    if (tabVisible && isActive.current) void refresh();
  });

  return { summary, busy, refresh };
}
