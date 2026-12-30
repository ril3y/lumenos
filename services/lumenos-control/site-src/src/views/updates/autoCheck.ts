// Which parts the Updates view checks by itself when it is opened. Pure decisions with no
// imports, so Node runs the tests directly (tests/update-autocheck.test.mjs).
// A check reaches the signed channel over the network, and root runs one update job at a time,
// so the view checks one part after the other and never more than once per part in five minutes.
import type { UpdatesStatus } from './types';

export type Part = 'ui' | 'os';
export const PARTS: readonly Part[] = ['ui', 'os'];
export const CHECK_OP = { ui: 'check', os: 'os-check' } as const;

/** A part checked (by anyone) or asked to check (by this page) more recently is left alone. */
export const FRESH_MS = 5 * 60 * 1000;

/** Client clock (ms) of this page's last check request per part, manual or automatic. */
export type Requested = Readonly<Partial<Record<Part, number>>>;

const INSTALL_STATES = ['installing', 'rebooting', 'restart-needed'];
const INSTALL_PHASES = ['downloading', 'verifying', 'staged', 'rebooting', 'trial'];

/** An install, restart or trial is under way on either part: nothing is checked automatically. */
export function installing(status: UpdatesStatus): boolean {
  return PARTS.some((part) => {
    const row = status[part];
    const progress = row.progress;
    return (
      INSTALL_STATES.includes(row.state ?? '') ||
      Boolean(progress && !progress.stale && INSTALL_PHASES.includes(progress.phase))
    );
  });
}

/** A check of this part is running now: this page's, or the Mirror's own timer. */
export function partChecking(row: {
  state?: string;
  progress?: { phase: string; stale: boolean } | null;
}): boolean {
  const progress = row.progress;
  return (
    row.state === 'checking' ||
    Boolean(progress && !progress.stale && progress.phase === 'checking')
  );
}

export function mayAutoCheck(
  part: Part,
  status: UpdatesStatus,
  nowMs: number,
  requested: Requested,
): boolean {
  if (installing(status)) return false;
  const row = status[part];
  if (row.can_check !== true) return false;
  if (part === 'os' && (status.os.admitted !== true || status.os.layout === 'single-root'))
    return false;
  const asked = requested[part];
  if (asked !== undefined && Math.abs(nowMs - asked) < FRESH_MS) return false;
  // The Mirror's clock stamps last_check; within five minutes either side of ours counts as fresh.
  const checked = row.last_check;
  if (typeof checked === 'number' && Math.abs(nowMs - checked * 1000) < FRESH_MS) return false;
  return true;
}

/** On opening the view: the parts to check, in order, from the first status read. */
export function planAutoChecks(status: UpdatesStatus, nowMs: number, requested: Requested): Part[] {
  return PARTS.filter((part) => mayAutoCheck(part, status, nowMs, requested));
}

/**
 * The next step for the waiting parts after a status read: start the first one that may run now;
 * keep waiting while another check runs (`running`); drop a part that can no longer be checked.
 */
export function nextAutoCheck(
  queue: readonly Part[],
  status: UpdatesStatus,
  running: boolean,
  nowMs: number,
  requested: Requested,
): { start: Part | null; waiting: Part[] } {
  const [head, ...rest] = queue;
  if (head === undefined) return { start: null, waiting: [] };
  if (mayAutoCheck(head, status, nowMs, requested)) return { start: head, waiting: rest };
  if (running && !installing(status)) return { start: null, waiting: [...queue] };
  return nextAutoCheck(rest, status, running, nowMs, requested);
}

/** How long a finished check is called "just now" in its tile. */
export const JUST_NOW_MS = 60 * 1000;
