import { useEffect, useRef, useState } from 'react';
import { api, errorText, hasStatus } from '../../api/client';
import { useDocumentVisibility } from '../../hooks/useDocumentVisibility';
import { useLatest } from '../../hooks/useLatest';
import { useOnShow } from '../../hooks/useOnShow';
import { useSession } from '../../hooks/useSession';
import { useView } from '../../hooks/useView';
import type { ServiceRow } from '../services/types';
import { serviceErrorMessage } from '../services/messages';

export interface MotionStatus {
  schema: 1;
  service: ServiceRow;
  presence: {
    status: 'fresh' | 'stale' | 'unavailable';
    reading_age_s: number | null;
    motion_age_s: number | null;
  };
  observed_mono_ms: number;
}

function valid(raw: unknown): raw is MotionStatus {
  if (!raw || typeof raw !== 'object') return false;
  const v = raw as MotionStatus;
  const age = (n: unknown) => n === null || (typeof n === 'number' && Number.isFinite(n) && n >= 0);
  return (
    v.schema === 1 &&
    v.service?.id === 'presence-cam' &&
    typeof v.service.active === 'string' &&
    ['off', 'manual', 'automatic'].includes(v.service.mode) &&
    typeof v.service.available === 'boolean' &&
    Array.isArray(v.service.privacy_blocked) &&
    ['fresh', 'stale', 'unavailable'].includes(v.presence?.status) &&
    age(v.presence?.reading_age_s) &&
    age(v.presence?.motion_age_s) &&
    (v.presence.status !== 'fresh' ||
      (typeof v.presence.reading_age_s === 'number' &&
        v.presence.reading_age_s <= 5 &&
        typeof v.presence.motion_age_s === 'number'))
  );
}

export function useMotionStatus() {
  const { visible } = useView();
  const shown = useLatest(visible);
  const { signin } = useSession();
  const [value, setValue] = useState<MotionStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [expired, setExpired] = useState(false);
  const [error, setError] = useState('');
  const [checked, setChecked] = useState('');
  const refs = useRef({
    generation: 0,
    busy: false,
    timer: 0,
    expiry: 0,
    deadline: 0,
    abort: null as AbortController | null,
  });

  function cancel(): void {
    const r = refs.current;
    r.generation++;
    r.abort?.abort();
    r.abort = null;
    r.busy = false;
    window.clearTimeout(r.timer);
    window.clearTimeout(r.expiry);
  }

  async function read(passive = false): Promise<void> {
    const r = refs.current;
    if (r.busy || !shown.current || document.visibilityState !== 'visible') return;
    window.clearTimeout(r.timer);
    r.busy = true;
    const generation = ++r.generation;
    const controller = new AbortController();
    r.abort = controller;
    const started = performance.now();
    if (r.deadline <= started) setExpired(true);
    setBusy(true);
    const timeout = window.setTimeout(() => controller.abort(), 8000);
    const current = () =>
      generation === r.generation && shown.current && document.visibilityState === 'visible';
    try {
      const next = await api<unknown>(
        '/owner/services/presence-cam/observations',
        'GET',
        undefined,
        { signal: controller.signal, passive },
      );
      if (!current()) return;
      if (!valid(next)) throw new Error('The motion status reply was incomplete.');
      const elapsed = performance.now() - started;
      const life =
        next.presence.status === 'fresh' ? 5000 - next.presence.reading_age_s! * 1000 : 10000;
      r.deadline = performance.now() + Math.max(0, life - elapsed);
      setValue(next);
      setExpired(life <= elapsed);
      setError('');
      setChecked(new Date().toLocaleTimeString());
      window.clearTimeout(r.expiry);
      r.expiry = window.setTimeout(() => setExpired(true), Math.max(0, life - elapsed));
    } catch (caught) {
      if (!current()) return;
      setValue(null);
      setError(
        controller.signal.aborted
          ? 'The motion status check timed out.'
          : serviceErrorMessage(caught),
      );
      if (hasStatus(caught, 401)) signin(errorText(caught));
    } finally {
      window.clearTimeout(timeout);
      if (current()) {
        r.busy = false;
        r.abort = null;
        setBusy(false);
        r.timer = window.setTimeout(() => void read(true), 2000);
      }
    }
  }

  useOnShow(() => void read());
  useDocumentVisibility((on) => {
    if (on) void read();
    else cancel();
  });
  const latestRead = useLatest(read);
  useEffect(() => {
    const changed = () => {
      cancel();
      void latestRead.current(true);
    };
    window.addEventListener('lumenos:owner-change', changed);
    if (visible) refs.current.timer = window.setTimeout(() => void latestRead.current(true), 0);
    else cancel();
    return () => {
      window.removeEventListener('lumenos:owner-change', changed);
      cancel();
    };
  }, [visible, latestRead]);
  return { value, busy, expired, error, checked, read };
}
