// The Look in view's state: one lookIn.ts state machine wired to the owner API, real timers and
// this page's lifecycle. The view is given up (POST stop, picture closed) on Stop, on leaving the
// view, on sign-out, on unmount, on pagehide and after a few seconds hidden.
import { useEffect, useState } from 'react';
import { api, ApiError, getCsrf } from '../../api/client';
import { useDocumentVisibility } from '../../hooks/useDocumentVisibility';
import { useLiveStatus } from '../../hooks/useLiveStatus';
import { useOwnerState } from '../../hooks/useOwnerState';
import { useSession } from '../../hooks/useSession';
import { useView } from '../../hooks/useView';
import { canLookIn, createLookIn, IDLE, type LookInState, type Reply } from './lookIn';
import { saysAsleep } from './messages';

const VIEW = '/owner/camera/view';
/** A renew or stop that takes longer than this counts as not answered. */
const QUICK_MS = 5000;

/** Starting waits for the Mirror's sign (up to about 9 s), through the shared API client. */
async function start(): Promise<Reply> {
  try {
    return { status: 200, body: await api(VIEW, 'POST') };
  } catch (error) {
    if (error instanceof ApiError)
      return { status: error.status, body: { error: error.code }, message: error.message };
    return { status: 0, body: null };
  }
}

/**
 * Renew and stop go straight to fetch: they run every 2 s or while the page is going away
 * (keepalive), and must not announce an owner change or wait a minute for an answer.
 */
async function post(path: string, keepalive: boolean): Promise<Reply> {
  try {
    const response = await fetch(path, {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      keepalive,
      signal: AbortSignal.timeout(QUICK_MS),
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': getCsrf() },
    });
    return { status: response.status, body: await response.json().catch(() => null) };
  } catch {
    return { status: 0, body: null };
  }
}

function every(fn: () => void, ms: number): () => void {
  const timer = window.setInterval(fn, ms);
  return () => window.clearInterval(timer);
}

function after(fn: () => void, ms: number): () => void {
  const timer = window.setTimeout(fn, ms);
  return () => window.clearTimeout(timer);
}

/** True when this Mirror's software can show its camera here (/owner/state capabilities). */
export function useCanLookIn(): boolean {
  return canLookIn(useOwnerState().capabilities);
}

export function useLookIn() {
  const { visible } = useView();
  const { signin } = useSession();
  const capable = useCanLookIn();
  const [state, setState] = useState<LookInState>(IDLE);
  const [look] = useState(() =>
    createLookIn({
      start,
      renew: (view) => post(VIEW + '/' + view + '/renew', false),
      stop: (view, keepalive) => post(VIEW + '/' + view + '/stop', keepalive),
      every,
      after,
      now: () => performance.now(),
      onChange: setState,
    }),
  );

  // Is the Mirror's screen in its Sleep hours? Read while this page is shown and no view is
  // starting or live (so the answer at the press is the one kept through the start). It only
  // chooses words: a wrong or missing answer never stops a start, the Mirror decides.
  const [asleep, setAsleep] = useState(false);
  const resting = state.phase === 'idle' || state.phase === 'ended';
  useLiveStatus<object>({
    path: '/owner/state',
    accept: (value): value is object => !!value && typeof value === 'object',
    canRead: () => capable && resting,
    apply: (next) => setAsleep(saysAsleep(next)),
    fail: () => setAsleep(false),
  });

  // Another page, sign-out, or the capability went away: give the view up and start over.
  useEffect(() => {
    if (!visible || !capable) look.leave();
  }, [visible, capable, look]);

  useEffect(() => {
    const leave = () => look.leave();
    window.addEventListener('pagehide', leave);
    return () => {
      window.removeEventListener('pagehide', leave);
      look.leave();
    };
  }, [look]);

  useDocumentVisibility((shown) => look.hidden(!shown));

  const startNow = async () => {
    await look.start();
    const now = look.state();
    if (now.phase === 'ended' && now.status === 401) signin(now.text || 'Please sign in.');
  };

  return {
    capable,
    state,
    asleep,
    start: () => void startNow(),
    stop: look.stop,
    pictureFailed: look.pictureFailed,
  };
}
