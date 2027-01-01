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
}
interface JobFacts {
  op: string;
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
      /** The new system was not healthy: this restart goes back to the earlier one. */
      fallingBack: boolean;
      from: string | null;
      to: string | null;
      since: number;
    }
  | { kind: 'finishing'; from: string | null; to: string | null; since: number }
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
  return { part, from: from ?? null, to: to ?? null, startedAt: now, restartAt: null, told: false };
}

function movingPhase(progress: ProgressFacts | null | undefined): string | undefined {
  return progress && !progress.stale ? progress.phase : undefined;
}

function running(os: OsFacts): string | null {
  return os.installed ?? os.version ?? null;
}

/** A flight for an install this page did not start (another tab, or an automatic install). */
function adopt(status: StatusFacts, now: number): Flight | null {
  const { os, ui } = status;
  const phase = movingPhase(os.progress);
  const target = os.progress?.available ?? os.available;
  if (os.state !== 'restart-needed') {
    if (os.state === 'rebooting' || RESTART_PHASES.includes(phase ?? ''))
      return { ...beginFlight('os', running(os), target, now), restartAt: now, told: true };
    if (os.state === 'installing' && os.job?.op === 'os-install')
      return beginFlight('os', running(os), target, now);
  }
  if (ui.state === 'installing' && ui.job?.op === 'install')
    return beginFlight('ui', ui.installed, ui.available, now);
  return null;
}

function restarting(flight: Flight, told: boolean, fallingBack: boolean, now: number): Step {
  const next: Flight = {
    ...flight,
    restartAt: flight.restartAt ?? now,
    told: flight.told || told,
  };
  const since = next.restartAt ?? now;
  const view: FlightView =
    now - since > WAIT_LIMIT_MS
      ? { kind: 'overdue', from: next.from, to: next.to, since }
      : { kind: 'restarting', told: next.told, fallingBack, from: next.from, to: next.to, since };
  return { flight: next, view };
}

function outcome(flight: Flight, result: OutcomeResult, version: string | null): Step {
  return {
    flight: null,
    view: { kind: 'outcome', part: flight.part, result, version, to: flight.to },
  };
}

function osStep(flight: Flight, os: OsFacts, now: number): Step {
  const state = os.state ?? '';
  const progress = os.progress;
  const phase = movingPhase(progress);
  const version = running(os);
  const installing: Step = {
    flight: { ...flight, restartAt: null, told: false },
    view: { kind: 'installing', part: 'os' },
  };
  if (state === 'installing') return installing;
  // The existing tile text says what these need: restart by hand, check again, or why it failed.
  if (SETTLED_ELSEWHERE.includes(state)) return { flight: null, view: NONE };
  if (progress?.phase === 'rolled_back' || state === 'rolled-back')
    return outcome(flight, 'went-back', version);
  if (state === 'committed' || (progress?.phase === 'committed' && progress.this_boot))
    return outcome(flight, 'updated', version);
  if (os.reason === 'boot_check_pending' || phase === 'trial') {
    const since = flight.restartAt ?? now;
    return {
      flight: { ...flight, restartAt: since },
      view: { kind: 'finishing', from: flight.from, to: flight.to, since },
    };
  }
  if (state === 'rebooting' || RESTART_PHASES.includes(phase ?? ''))
    return restarting(flight, true, progress?.result === 'unhealthy', now);
  if (BEFORE_RESTART.includes(phase ?? '')) return installing;
  if (flight.to && version === flight.to) return outcome(flight, 'updated', version);
  if (flight.restartAt !== null && version && version === flight.from)
    return outcome(flight, 'not-installed', version);
  if (flight.restartAt === null && now - flight.startedAt < START_GRACE_MS) return installing;
  return { flight: null, view: NONE };
}

function uiStep(flight: Flight, ui: UiFacts, now: number): Step {
  const state = ui.state ?? '';
  const phase = movingPhase(ui.progress);
  const installing: Step = { flight, view: { kind: 'installing', part: 'ui' } };
  if (state === 'installing' || UI_MOVING.includes(phase ?? '')) return installing;
  if (UI_SETTLED_ELSEWHERE.includes(state)) return { flight: null, view: NONE };
  if (state === 'rolled-back' || ui.progress?.phase === 'rolled_back')
    return outcome(flight, 'went-back', ui.installed ?? null);
  if (flight.to && ui.installed === flight.to) return outcome(flight, 'updated', ui.installed);
  if (now - flight.startedAt < START_GRACE_MS) return installing;
  return { flight: null, view: NONE };
}

/** The Mirror may be about to restart for an OS update: losing it is expected, not an error. */
function mayRestart(os: OsFacts | undefined): boolean {
  if (!os || os.state === 'restart-needed') return false;
  if (os.state === 'installing' || os.state === 'rebooting') return true;
  return [...BEFORE_RESTART, ...RESTART_PHASES, 'trial'].includes(movingPhase(os.progress) ?? '');
}

/** What the page shows after one status answer, and what to remember. */
export function step(flight: Flight | null, reading: Reading, now: number): Step {
  if (reading.kind === 'signed-out') {
    if (!flight) return { flight: null, view: NONE };
    return { flight, view: { kind: 'sign-in', restarted: flight.restartAt !== null } };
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
    return restarting(current, false, false, now);
  }
  const current = flight ?? adopt(reading.status, now);
  if (!current) return { flight: null, view: NONE };
  return current.part === 'os'
    ? osStep(current, reading.status.os, now)
    : uiStep(current, reading.status.ui, now);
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
export const USUAL_WAIT = 'This usually takes 2 to 5 minutes.';

/** Under the Sign in button, while a flight is remembered and the session is gone. A session
 * that ends long after the restart ended for another reason, so the notice lasts an hour. */
export function signInNotice(flight: Flight | null, now: number): string | null {
  if (!flight || flight.part !== 'os') return null;
  if (now - (flight.restartAt ?? flight.startedAt) > 2 * WAIT_LIMIT_MS) return null;
  return flight.restartAt !== null ? SIGN_IN_RESTARTED : SIGN_IN_UPDATING;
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
    if (view.fallingBack)
      return {
        headline:
          'The new version did not start correctly. The Mirror is restarting to go back to ' +
          (view.from ?? 'the version it had') +
          '.',
        detail: keep,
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
