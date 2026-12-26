import { useEffect, useRef } from 'react';
import { api } from '../api/client';
import { useLatest } from './useLatest';
import { useView } from './useView';

export const OWNER_CHANGE = 'lumenos:owner-change';

/** Visible-only, cancellable evidence refresh. Form drafts belong to the caller. */
export function useLiveStatus<T>(options: {
  path: string;
  accept: (value: unknown) => value is T;
  canRead: () => boolean;
  apply: (value: T) => void;
  fail: (error: unknown) => void;
  intervalMs?: number;
}) {
  const { visible } = useView();
  const latest = useLatest(options);
  const state = useRef({
    generation: 0,
    timer: 0,
    abort: null as AbortController | null,
    resume: null as (() => void) | null,
  });
  function cancel() {
    const r = state.current;
    ++r.generation;
    window.clearTimeout(r.timer);
    r.abort?.abort();
    r.abort = null;
  }
  useEffect(() => {
    let alive = true;
    const r = state.current;
    const shown = () => alive && visible && document.visibilityState === 'visible';
    async function read() {
      if (!shown()) return;
      if (!latest.current.canRead()) {
        r.timer = window.setTimeout(() => void read(), 1000);
        return;
      }
      const generation = ++r.generation;
      const controller = new AbortController();
      r.abort = controller;
      const timeout = window.setTimeout(() => controller.abort(), 10000);
      const current = () => shown() && generation === r.generation;
      try {
        const value = await api<unknown>(latest.current.path, 'GET', undefined, {
          signal: controller.signal,
          passive: true,
        });
        if (!current()) return;
        if (!latest.current.accept(value)) throw new Error('The status reply was incomplete.');
        latest.current.apply(value);
      } catch (error) {
        if (current()) latest.current.fail(error);
      } finally {
        window.clearTimeout(timeout);
        if (current()) {
          r.abort = null;
          r.timer = window.setTimeout(() => void read(), latest.current.intervalMs ?? 5000);
        }
      }
    }
    r.resume = () => {
      if (shown())
        r.timer = window.setTimeout(() => void read(), latest.current.intervalMs ?? 5000);
    };
    const restart = () => {
      cancel();
      if (shown()) r.timer = window.setTimeout(() => void read(), 0);
    };
    document.addEventListener('visibilitychange', restart);
    window.addEventListener(OWNER_CHANGE, restart);
    restart();
    return () => {
      alive = false;
      cancel();
      r.resume = null;
      document.removeEventListener('visibilitychange', restart);
      window.removeEventListener(OWNER_CHANGE, restart);
    };
  }, [visible, latest]);
  return {
    cancel: () => {
      cancel();
      state.current.resume?.();
    },
  };
}
