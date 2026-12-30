// Per-part check bookkeeping for the Updates view: which part is checking or waiting its turn,
// which one just finished, and the parts still to check automatically after the view opened.
// useUpdates sends the requests; this hook only decides and remembers.
import { useEffect, useRef, useState } from 'react';
import {
  JUST_NOW_MS,
  nextAutoCheck,
  partChecking,
  PARTS,
  planAutoChecks,
  type Part,
} from './autoCheck';
import type { UpdatesStatus } from './types';

export interface PartCheck {
  /** checking: requested by this page, result not seen yet. waiting: next in line. */
  phase?: 'checking' | 'waiting';
  /** A check finished within the last minute. */
  done?: boolean;
  /** Why this page's last check request was refused. */
  error?: string;
}
export type Checks = Readonly<Record<Part, PartCheck>>;

const NONE: Checks = { ui: {}, os: {} };

export function useChecks() {
  const [checks, setChecks] = useState<Checks>(NONE);
  const armed = useRef(false);
  const queue = useRef<Part[]>([]);
  const requested = useRef<Partial<Record<Part, number>>>({});
  // A check of the part was seen running (or requested here) and its result is still to come.
  const pending = useRef<Record<Part, boolean>>({ ui: false, os: false });
  const timers = useRef<Partial<Record<Part, number>>>({});

  function patch(part: Part, next: PartCheck) {
    setChecks((current) => ({ ...current, [part]: next }));
  }

  function setWaiting(parts: readonly Part[]) {
    queue.current = [...parts];
    setChecks((current) => {
      const next = { ...current };
      for (const part of PARTS) {
        if (parts.includes(part)) next[part] = { phase: 'waiting' };
        else if (current[part].phase === 'waiting') next[part] = {};
      }
      return next;
    });
  }

  /** The view was opened: the next status read decides what to check. */
  function arm() {
    armed.current = true;
  }

  /** A check request for `part` is about to be sent (by the owner or automatically). */
  function began(part: Part) {
    requested.current[part] = Date.now();
    pending.current[part] = true;
    window.clearTimeout(timers.current[part]);
    if (queue.current.includes(part)) queue.current = queue.current.filter((p) => p !== part);
    patch(part, { phase: 'checking' });
  }

  /** The request was refused: say why in the tile and stop checking automatically. */
  function refused(part: Part, error: string) {
    pending.current[part] = false;
    setWaiting([]);
    patch(part, { error });
  }

  /** An install was asked for: the tile reports the install now, not the earlier check. */
  function forget() {
    setChecks((current) => {
      const next = { ...current };
      for (const part of PARTS) if (!current[part].phase) next[part] = {};
      return next;
    });
  }

  /** The status could not be read: nothing is known, so nothing is checked automatically. */
  function lost() {
    armed.current = false;
    setWaiting([]);
  }

  /** A fresh status arrived. Returns the part whose automatic check should start now. */
  function observe(status: UpdatesStatus, running: boolean): Part | null {
    for (const part of PARTS) {
      if (partChecking(status[part])) pending.current[part] = true;
      else if (pending.current[part]) {
        pending.current[part] = false;
        patch(part, { done: true });
        window.clearTimeout(timers.current[part]);
        timers.current[part] = window.setTimeout(
          () => setChecks((current) => (current[part].done ? { ...current, [part]: {} } : current)),
          JUST_NOW_MS,
        );
      }
    }
    const now = Date.now();
    const planned = armed.current;
    if (planned) {
      armed.current = false;
      queue.current = planAutoChecks(status, now, requested.current);
    }
    const before = queue.current;
    const step = nextAutoCheck(before, status, running, now, requested.current);
    if (planned || step.waiting.length !== before.length) setWaiting(step.waiting);
    return step.start;
  }

  useEffect(() => {
    const all = timers.current;
    return () => PARTS.forEach((part) => window.clearTimeout(all[part]));
  }, []);

  return { checks, arm, began, refused, forget, lost, observe };
}
