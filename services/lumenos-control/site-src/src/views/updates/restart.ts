// An install in flight, followed across the Mirror's restart. Pure decisions with no imports, so
// Node runs the tests directly: what the page shows from the moment an install starts until the
// Mirror's own record says how it ended. Nothing here decides an outcome by itself; every verdict
// is read from the status the Mirror reports (state, phase, versions).

export type FlightPart = 'os' | 'ui';

/** The fact "an install was started from this page", kept in sessionStorage across a reload. */
export interface Flight {
  part: FlightPart;
  from: string | null;
  to: string | null;
  /** Browser clock, ms: when the install was seen starting. */
  startedAt: number;
  /** Browser clock, ms: when the restart began (reported, or when the Mirror stopped answering). */
  restartAt: number | null;
  /** The Mirror itself reported the restart (not only inferred from failed requests). */
  told: boolean;
  /** The Mirror reported the new version unhealthy and is restarting to try it again. */
  retrying: boolean;
}

interface Notes {
  title: string;
  items: string[];
}
interface ProgressFacts {
  phase: string;
  result?: string | null;
  available?: string | null;
  stale?: boolean;
  this_boot?: boolean;
  installed_notes?: Notes | null;
  last_error?: string | null;
  policy_fault?: unknown;
}
interface JobFacts {
  op: string;
  id?: string;
  phase?: string;
}
export interface OsFacts {
  state?: string;
  reason?: string | null;
  version?: string | null;
  installed?: string | null;
  available?: string | null;
  job?: JobFacts | null;
  progress?: ProgressFacts | null;
}
export interface UiFacts {
  state?: string;
  installed?: string | null;
  available?: string | null;
  job?: JobFacts | null;
  progress?: ProgressFacts | null;
}
export interface StatusFacts {
  ui: UiFacts;
  os: OsFacts;
}

/** One answer (or none) to a status request. `last` is the newest status read before it. */
export type Reading =
  | { kind: 'status'; status: StatusFacts }
  | { kind: 'unreachable'; last: StatusFacts | null }
  | { kind: 'signed-out' };

export type OutcomeResult = 'updated' | 'went-back' | 'not-installed';

export type FlightView =
  | { kind: 'none' }
  | { kind: 'installing'; part: FlightPart }
  | {
      kind: 'restarting';
      /** The Mirror said it was restarting; false when it only stopped answering. */
      told: boolean;
      /** The new system was not healthy on a try: this restart tries it again. Whether the Mirror
       * goes back is only known once it records the rollback. */
      retrying: boolean;
      from: string | null;
      to: string | null;
      since: number;
    }
  | {
      kind: 'finishing';
      from: string | null;
      to: string | null;
      since: number;
      /** The Mirror answers but the updater's record cannot be read: nothing is known of the check. */
      unread?: true;
    }
  | { kind: 'overdue'; from: string | null; to: string | null; since: number }
  | { kind: 'sign-in'; restarted: boolean }
  | {
      kind: 'outcome';
      part: FlightPart;
      result: OutcomeResult;
      /** What the Mirror runs now. */
      version: string | null;
      /** What the install was for. */
      to: string | null;
      /** The Mirror's record this result was read from (recordOf): it holds only while that stands. */
      record: string;
    };

export interface Step {
  /** The flight to remember; null clears it. */
  flight: Flight | null;
  view: FlightView;
}

/** After this long away the page says the Mirror has not come back (it keeps checking). */
export const WAIT_LIMIT_MS = 30 * 60_000;
/** A remembered flight older than this says nothing about now and is dropped. */
export const STALE_MS = 12 * 3600_000;
/** A just-accepted install may not show in the status yet. */
export const START_GRACE_MS = 60_000;
/** A status request made while the Mirror is away gives up after this long. */
export const AWAY_TIMEOUT_MS = 8000;
export const STORAGE_KEY = 'lumenos.update.flight';

const NONE: FlightView = { kind: 'none' };
const RESTART_PHASES = ['staged', 'rebooting'];
const BEFORE_RESTART = ['downloading', 'verifying'];
const SETTLED_ELSEWHERE = [
  'restart-needed',
  'stale',
  'result-unconfirmed',
  'failed',
  'interrupted',
  'busy-refused',
];
const UI_MOVING = ['downloading', 'verifying', 'staged', 'rebooting', 'trial'];
const UI_SETTLED_ELSEWHERE = ['failed', 'rollback-failed', 'interrupted', 'recovery-required'];

function text(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 && value.length <= 64 ? value : null;
}

/** The stored flight, or null for anything missing, malformed, from the future or stale. */
export function parseFlight(raw: string | null | undefined, now: number): Flight | null {
  if (!raw) return null;
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!value || typeof value !== 'object') return null;
  const v = value as Record<string, unknown>;
  if (v.part !== 'os' && v.part !== 'ui') return null;
  if (typeof v.startedAt !== 'number' || !Number.isFinite(v.startedAt)) return null;
  if (v.startedAt > now + 60_000 || now - v.startedAt > STALE_MS) return null;
  const restartAt =
    typeof v.restartAt === 'number' && Number.isFinite(v.restartAt) && v.restartAt <= now + 60_000
      ? v.restartAt
      : null;
  return {
    part: v.part,
    from: text(v.from),
    to: text(v.to),
    startedAt: v.startedAt,
    restartAt,
    told: v.told === true && restartAt !== null,
    retrying: v.retrying === true && restartAt !== null,
  };
}

export function serializeFlight(flight: Flight): string {
  return JSON.stringify(flight);
}

/** An install was accepted by the Mirror just now. */
export function beginFlight(
  part: FlightPart,
  from: string | null | undefined,
  to: string | null | undefined,
  now: number,
): Flight {
  return {
    part,
    from: from ?? null,
    to: to ?? null,
    startedAt: now,
    restartAt: null,
    told: false,
    retrying: false,
  };
}

function movingPhase(progress: ProgressFacts | null | undefined): string | undefined {
  return progress && !progress.stale ? progress.phase : undefined;
}

function running(os: OsFacts): string | null {
  return os.installed ?? os.version ?? null;
}

/** Nothing is restarting: the restart was refused, or a failed safeguard paused updates. The
 * tile's own text says what is needed. */
function paused(os: OsFacts): boolean {
  return (
    os.state === 'restart-needed' ||
    os.reason === 'update_policy_failed' ||
    Boolean(os.progress?.policy_fault)
  );
}

/** A flight for an install this page did not start (another tab, or an automatic install). */
function adopt(status: StatusFacts, now: number): Flight | null {
  const { os, ui } = status;
  const phase = movingPhase(os.progress);
  const target = os.progress?.available ?? os.available;
  if (!paused(os)) {
    // The state, not the phase alone: a failed or paused Mirror can still name a restart phase.
    if (os.state === 'rebooting' || (os.state === 'busy' && RESTART_PHASES.includes(phase ?? '')))
      return { ...beginFlight('os', running(os), target, now), restartAt: now, told: true };
    if (os.state === 'installing' && os.job?.op === 'os-install')
      return beginFlight('os', running(os), target, now);
  }
  if (ui.state === 'installing' && ui.job?.op === 'install')
    return beginFlight('ui', ui.installed, ui.available, now);
  return null;
}

function awayView(flight: Flight, since: number, now: number): FlightView {
  const { from, to, told, retrying } = flight;
  return now - since > WAIT_LIMIT_MS
    ? { kind: 'overdue', from, to, since }
    : { kind: 'restarting', told, retrying, from, to, since };
}

/** `retrying`: what the Mirror just reported, or null when it did not answer (keep what it said). */
function restarting(flight: Flight, told: boolean, retrying: boolean | null, now: number): Step {
  const next: Flight = {
    ...flight,
    restartAt: flight.restartAt ?? now,
    told: flight.told || told,
    retrying: retrying ?? flight.retrying,
  };
  return { flight: next, view: awayView(next, next.restartAt ?? now, now) };
}

/** Before any answer after a reload: a remembered restart is shown from the flight alone. */
export function restoredView(flight: Flight | null, now: number): FlightView {
  if (!flight || flight.part !== 'os' || flight.restartAt === null) return NONE;
  return awayView(flight, flight.restartAt, now);
}

/** What the Mirror reports about one part, as one comparable value. A shown result is dropped
 * as soon as this differs: a new job, a check, a failure or any later state supersedes it. */
export function recordOf(part: FlightPart, status: StatusFacts): string {
  const facts = status[part];
  const progress = facts.progress;
  return JSON.stringify([
    facts.state ?? null,
    facts.installed ?? null,
    part === 'os' ? (status.os.version ?? null) : null,
    facts.job?.id ?? null,
    facts.job?.phase ?? null,
    progress
      ? [
          progress.phase,
          progress.result ?? null,
          Boolean(progress.stale),
          progress.last_error ?? null,
        ]
      : null,
  ]);
}

/** A result already on the page, after one more answer: kept only while the Mirror's record is
 * exactly the one it was read from. A failed read, a lost session or any change ends it. */
export function heldOutcome(shown: FlightView, reading: Reading): FlightView {
  if (shown.kind !== 'outcome' || reading.kind !== 'status') return NONE;
  return recordOf(shown.part, reading.status) === shown.record ? shown : NONE;
}

function outcome(
  flight: Flight,
  result: OutcomeResult,
  version: string | null,
  record: string,
): Step {
  return {
    flight: null,
    view: { kind: 'outcome', part: flight.part, result, version, to: flight.to, record },
  };
}

function osStep(flight: Flight, status: StatusFacts, now: number): Step {
  const os = status.os;
  const record = recordOf('os', status);
  const state = os.state ?? '';
  const progress = os.progress;
  const phase = movingPhase(progress);
  const version = running(os);
  const installing: Step = {
    flight: { ...flight, restartAt: null, told: false, retrying: false },
    view: { kind: 'installing', part: 'os' },
  };
  if (state === 'installing') return installing;
  // A try of the new version was judged unhealthy and the Mirror restarts to try again. While
  // that boot is unconfirmed the state reads `failed`, so this comes before the settled states.
  if (paused(os)) return { flight: null, view: NONE };
  if (phase === 'rebooting' && progress?.result === 'unhealthy')
    return restarting(flight, true, true, now);
  // The existing tile text says what these need: restart by hand, check again, or why it failed.
  if (SETTLED_ELSEWHERE.includes(state)) return { flight: null, view: NONE };
  if (progress?.phase === 'rolled_back' || state === 'rolled-back')
    return outcome(flight, 'went-back', version, record);
  // Success is the Mirror's committed record for the version this install was for, nothing less.
  if (state === 'committed' || (progress?.phase === 'committed' && progress.this_boot))
    return flight.to && version === flight.to
      ? outcome(flight, 'updated', version, record)
      : { flight: null, view: NONE };
  if (os.reason === 'boot_check_pending' || phase === 'trial') {
    const since = flight.restartAt ?? now;
    return {
      flight: { ...flight, restartAt: since },
      view: { kind: 'finishing', from: flight.from, to: flight.to, since },
    };
  }
  if (state === 'rebooting' || RESTART_PHASES.includes(phase ?? ''))
    return restarting(flight, true, false, now);
  if (BEFORE_RESTART.includes(phase ?? '')) return installing;
  if (flight.restartAt === null)
    return now - flight.startedAt < START_GRACE_MS ? installing : { flight: null, view: NONE };
  // The updater's record cannot be read: the version shown is then only the system's own name,
  // not a result. Keep following and declare nothing.
  if (state === 'status-unavailable' || !progress)
    return now - flight.restartAt > WAIT_LIMIT_MS
      ? { flight: null, view: NONE }
      : {
          flight,
          view: {
            kind: 'finishing',
            from: flight.from,
            to: flight.to,
            since: flight.restartAt,
            unread: true,
          },
        };
  if (version && version === flight.from) return outcome(flight, 'not-installed', version, record);
  return { flight: null, view: NONE };
}

function uiStep(flight: Flight, status: StatusFacts, now: number): Step {
  const ui = status.ui;
  const record = recordOf('ui', status);
  const state = ui.state ?? '';
  const phase = movingPhase(ui.progress);
  const installing: Step = { flight, view: { kind: 'installing', part: 'ui' } };
  if (state === 'installing' || UI_MOVING.includes(phase ?? '')) return installing;
  if (UI_SETTLED_ELSEWHERE.includes(state)) return { flight: null, view: NONE };
  if (state === 'rolled-back' || ui.progress?.phase === 'rolled_back')
    return outcome(flight, 'went-back', ui.installed ?? null, record);
  if (flight.to && ui.installed === flight.to)
    return outcome(flight, 'updated', ui.installed, record);
  if (now - flight.startedAt < START_GRACE_MS) return installing;
  return { flight: null, view: NONE };
}

/** The Mirror may be about to restart for an OS update: losing it is expected, not an error. */
function mayRestart(os: OsFacts | undefined): boolean {
  if (!os || paused(os)) return false;
  if (os.state === 'installing' || os.state === 'rebooting') return true;
  return [...BEFORE_RESTART, ...RESTART_PHASES, 'trial'].includes(movingPhase(os.progress) ?? '');
}

/** What the page shows after one status answer, and what to remember. */
export function step(flight: Flight | null, reading: Reading, now: number): Step {
  if (reading.kind === 'signed-out') {
    if (!flight) return { flight: null, view: NONE };
    return {
      flight,
      view: { kind: 'sign-in', restarted: flight.restartAt !== null && flight.told },
    };
  }
  if (reading.kind === 'unreachable') {
    const os = reading.last?.os;
    let current = flight;
    if (!current && mayRestart(os)) {
      const told =
        os?.state === 'rebooting' || RESTART_PHASES.includes(movingPhase(os?.progress) ?? '');
      current = {
        ...beginFlight(
          'os',
          os ? running(os) : null,
          os?.progress?.available ?? os?.available,
          now,
        ),
        told,
      };
    }
    if (!current) return { flight: null, view: NONE };
    // The Mirror's own software does not restart the system: a failed read there is an error.
    if (current.part === 'ui') return { flight: current, view: { kind: 'installing', part: 'ui' } };
    return restarting(current, false, null, now);
  }
  const current = flight ?? adopt(reading.status, now);
  if (!current) return { flight: null, view: NONE };
  return current.part === 'os'
    ? osStep(current, reading.status, now)
    : uiStep(current, reading.status, now);
}

/** The Mirror is expected to be away: requests that fail are not errors. */
export function isAway(view: FlightView): boolean {
  return view.kind === 'restarting' || view.kind === 'overdue';
}

/** When to ask again while a flight is up, or null to stop (hidden tab, nothing to wait for). */
export function pollDelay(view: FlightView, now: number, visible: boolean): number | null {
  if (!visible) return null;
  if (view.kind === 'restarting') {
    const away = now - view.since;
    return away < 60_000 ? 3000 : away < 5 * 60_000 ? 5000 : 10_000;
  }
  if (view.kind === 'overdue') return 30_000;
  if (view.kind === 'finishing' || view.kind === 'installing') return 2000;
  return null;
}

/** "45 s", "2 min 05 s". */
export function elapsedText(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return minutes ? minutes + ' min ' + String(seconds).padStart(2, '0') + ' s' : seconds + ' s';
}

export const SIGN_IN_RESTARTED =
  'The Mirror restarted to finish updating. Sign in to see the result.';
export const SIGN_IN_UPDATING = 'An update was running. Sign in to see the result.';
export const SIGN_IN_GAP =
  'The Mirror stopped answering for a moment. Sign in to see where the update is.';
export const USUAL_WAIT = 'This usually takes 2 to 5 minutes.';

/** Under the Sign in button, while a flight is remembered and the session is gone. A session
 * that ends long after the restart ended for another reason, so the notice lasts an hour. */
export function signInNotice(flight: Flight | null, now: number): string | null {
  if (!flight || flight.part !== 'os') return null;
  if (now - (flight.restartAt ?? flight.startedAt) > 2 * WAIT_LIMIT_MS) return null;
  // Only a restart the Mirror itself reported is called one; a gap that was merely noticed is not.
  if (flight.restartAt === null) return SIGN_IN_UPDATING;
  return flight.told ? SIGN_IN_RESTARTED : SIGN_IN_GAP;
}

export interface WaitText {
  headline: string;
  detail: string;
  tone: 'info' | 'warn';
}

/** The words for a view that waits on the Mirror; null for every other view. */
export function waitText(view: FlightView): WaitText | null {
  if (view.kind === 'restarting') {
    const keep = USUAL_WAIT + ' Keep this page open. It will tell you when the Mirror is back.';
    if (view.retrying)
      return {
        headline:
          'The new version did not start correctly. The Mirror is restarting to try it again.',
        detail:
          'If it still does not start, the Mirror goes back to ' +
          (view.from ?? 'the version it had') +
          ' by itself. Keep this page open. It will tell you how this ends.',
        tone: 'info',
      };
    return {
      headline: view.told
        ? 'The update is installed. The Mirror is restarting.'
        : 'The Mirror stopped answering. It is most likely restarting to finish the update.',
      detail: keep,
      tone: 'info',
    };
  }
  if (view.kind === 'finishing' && view.unread)
    return {
      headline: 'The Mirror is responding. Waiting for the update result.',
      detail: 'Keep this page open to see the result.',
      tone: 'info',
    };
  if (view.kind === 'finishing')
    return {
      headline: 'The Mirror is back and is checking the new version.',
      detail: 'This takes a minute or two. Keep this page open to see the result.',
      tone: 'info',
    };
  if (view.kind === 'overdue')
    return {
      headline: 'The Mirror has not come back.',
      detail:
        'It may still be restarting; if this stays, it needs a look in person. This page keeps checking.',
      tone: 'warn',
    };
  return null;
}

export interface OutcomeText {
  text: string;
  tone: 'ok' | 'warn';
}

/** The result in plain words, from what the Mirror reports it runs now. */
export function outcomeText(view: FlightView): OutcomeText | null {
  if (view.kind !== 'outcome') return null;
  const now = view.version ?? 'the version it had';
  if (view.part === 'ui') {
    if (view.result === 'updated')
      return {
        text: 'Mirror software is now ' + now + '. The Mirror’s screen reloaded.',
        tone: 'ok',
      };
    return {
      text:
        'The update did not work, so the Mirror’s software went back to ' +
        now +
        '. Nothing was lost.',
      tone: 'warn',
    };
  }
  if (view.result === 'updated')
    return { text: 'Updated to LumenOS ' + (view.version ?? view.to ?? '') + '.', tone: 'ok' };
  if (view.result === 'went-back')
    return {
      text:
        'The update did not start correctly, so the Mirror went back to ' +
        now +
        '. Nothing was lost.',
      tone: 'warn',
    };
  return {
    text:
      'The Mirror restarted and still runs ' +
      now +
      (view.to
        ? '. LumenOS ' + view.to + ' was not installed.'
        : '. The update was not installed.') +
      ' Nothing was lost.',
    tone: 'warn',
  };
}
