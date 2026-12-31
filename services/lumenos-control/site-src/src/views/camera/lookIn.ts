// The "Look in" state machine: idle → starting → live → ended. Pure TypeScript with no imports
// (the server calls, timers and clock are passed in), so Node runs the tests directly
// (tests/camera-look-in.test.mjs). The Mirror shows its "Camera is being viewed" sign for as long
// as a view is held; this page keeps the view alive with a renew every 2 s and gives it up (stop)
// whenever it stops showing the picture.

export type Phase = 'idle' | 'starting' | 'live' | 'ended';

export interface LookInState {
  phase: Phase;
  /** The live view's id (32 hex), '' otherwise. */
  view: string;
  /** The live picture's address, '' unless live. */
  src: string;
  /** Seconds left of this view, and the most one view lasts. */
  left_s: number;
  max_s: number;
  /** Why the view ended or did not start: a server refusal code, one of END, or VIEW_ENDED
   *  followed by the Mirror's own reason for ending a view that was live. */
  reason: string;
  /** The API client's own sentence for a refusal this page has no words for. */
  text: string;
  /** The HTTP status of a refused start (401: the session ended), else 0. */
  status: number;
}

/** A server answer. `status` 0 means no answer at all. */
export interface Reply {
  status: number;
  body: unknown;
  message?: string;
}

export interface LookInDeps {
  /** POST /owner/camera/view */
  start: () => Promise<Reply>;
  /** POST /owner/camera/view/<view>/renew */
  renew: (view: string) => Promise<Reply>;
  /** POST /owner/camera/view/<view>/stop; `keepalive` when the page is going away. */
  stop: (view: string, keepalive: boolean) => Promise<unknown>;
  /** Call `fn` every `ms` until the returned function is called. */
  every: (fn: () => void, ms: number) => () => void;
  /** Call `fn` once after `ms` unless the returned function is called first. */
  after: (fn: () => void, ms: number) => () => void;
  /** A clock in milliseconds. */
  now: () => number;
  onChange: (state: LookInState) => void;
}

export const RENEW_MS = 2000;
/** A hidden page gives the view up after this long. */
export const HIDDEN_MS = 5000;
/** Renews that got no answer in a row before the page gives up (the Mirror's lease is 6 s). */
export const MISSED_RENEWS = 3;
const DEFAULT_MAX_S = 600;

/** Reasons this page gives itself (the others are the server's refusal codes). */
export const END = {
  stopped: 'stopped',
  lost: 'lost',
  timeUp: 'time_up',
  hidden: 'hidden',
  failed: 'failed',
} as const;

/** Marks a reason the Mirror gave for ending a live view (the `reason` of its 404 answer). */
export const VIEW_ENDED = 'ended:';

export const IDLE: LookInState = {
  phase: 'idle',
  view: '',
  src: '',
  left_s: 0,
  max_s: 0,
  reason: '',
  text: '',
  status: 0,
};

/** Why the Mirror says a live view is over: its own reason when it gave one. */
function goneReason(reply: Reply): string {
  if (reply.status === 401) return VIEW_ENDED + 'session_ended';
  const reason = reply.status === 404 ? field(reply.body, 'reason') : undefined;
  return typeof reason === 'string' && /^[a-z_]{1,40}$/.test(reason)
    ? VIEW_ENDED + reason
    : END.lost;
}

function field(body: unknown, key: string): unknown {
  return typeof body === 'object' && body !== null
    ? (body as Record<string, unknown>)[key]
    : undefined;
}

/** True only when /owner/state says this Mirror can show its camera to the owner. */
export function canLookIn(capabilities: unknown): boolean {
  return field(capabilities, 'camera_view') === true;
}

export function streamPath(view: string): string {
  return '/owner/camera/view/' + view + '/stream';
}

export interface LookIn {
  state: () => LookInState;
  /** The owner pressed Look in. */
  start: () => Promise<void>;
  /** The owner pressed Stop (or Cancel while starting). */
  stop: () => void;
  /** The picture failed to load or broke off. */
  pictureFailed: () => void;
  /** The page became hidden or visible again. */
  hidden: (hidden: boolean) => void;
  /** The view left the screen: another page, sign-out, unmount or pagehide. Back to idle. */
  leave: () => void;
}

export function createLookIn(deps: LookInDeps): LookIn {
  let state = IDLE;
  // Bumped on every change of phase, so a late answer for an older phase is ignored.
  let turn = 0;
  let timers: (() => void)[] = [];
  let cancelHidden: (() => void) | null = null;
  let startedAt = 0;
  let missed = 0;
  let renewing = false;

  const set = (next: LookInState) => {
    state = next;
    deps.onChange(state);
  };

  const clear = () => {
    for (const cancel of timers) cancel();
    timers = [];
  };

  const giveUp = (view: string, keepalive: boolean) => {
    void Promise.resolve()
      .then(() => deps.stop(view, keepalive))
      .catch(() => undefined);
  };

  /** Leave starting or live for `next`; tell the Mirror to stop unless it already has. */
  const finish = (next: LookInState, tell: boolean, keepalive = false) => {
    const view = state.view;
    turn += 1;
    clear();
    if (tell && view) giveUp(view, keepalive);
    set(next);
  };

  const ended = (reason: string, text = '', status = 0): LookInState => ({
    ...IDLE,
    phase: 'ended',
    max_s: state.max_s,
    reason,
    text,
    status,
  });

  const renew = async () => {
    if (renewing || state.phase !== 'live') return;
    const mine = turn;
    const view = state.view;
    renewing = true;
    let reply: Reply;
    try {
      reply = await deps.renew(view);
    } catch {
      reply = { status: 0, body: null };
    } finally {
      renewing = false;
    }
    if (mine !== turn) return;
    if (reply.status >= 200 && reply.status < 300) {
      missed = 0;
      return;
    }
    // Gone, or this session may no longer hold it: the Mirror has already ended the view.
    if (reply.status === 404 || reply.status === 401 || reply.status === 403) {
      finish(ended(goneReason(reply)), false);
      return;
    }
    missed += 1;
    if (missed >= MISSED_RENEWS) finish(ended(END.lost), true);
  };

  /** The picture broke off: take it off the page at once, then ask the Mirror why. It answers a
   *  renew for an ended view with its reason; if it still holds the view, give it up. */
  const pictureFailed = async () => {
    if (state.phase !== 'live') return;
    const view = state.view;
    finish(ended(END.lost), false);
    const mine = turn;
    let reply: Reply;
    try {
      reply = await deps.renew(view);
    } catch {
      reply = { status: 0, body: null };
    }
    if (reply.status !== 404 && reply.status !== 401) {
      giveUp(view, false);
      return;
    }
    const reason = goneReason(reply);
    if (mine === turn && reason !== END.lost) set(ended(reason));
  };

  const tick = () => {
    if (state.phase !== 'live') return;
    const left = state.max_s - Math.floor((deps.now() - startedAt) / 1000);
    if (left <= 0) finish(ended(END.timeUp), true);
    else if (left !== state.left_s) set({ ...state, left_s: left });
  };

  const start = async () => {
    if (state.phase === 'starting' || state.phase === 'live') return;
    turn += 1;
    const mine = turn;
    set({ ...IDLE, phase: 'starting' });
    let reply: Reply;
    try {
      reply = await deps.start();
    } catch {
      reply = { status: 0, body: null };
    }
    const id = field(reply.body, 'view');
    const view =
      reply.status === 200 && typeof id === 'string' && /^[0-9a-f]{32}$/.test(id) ? id : '';
    if (mine !== turn) {
      // Cancelled or left while the Mirror was turning its sign on: give the view straight back.
      if (view) giveUp(view, true);
      return;
    }
    if (!view) {
      const code = field(reply.body, 'error');
      const reason = typeof code === 'string' && code ? code : END.failed;
      set(ended(reason, reply.message ?? '', reply.status));
      return;
    }
    const max = field(reply.body, 'max_s');
    const max_s = typeof max === 'number' && max > 0 ? Math.floor(max) : DEFAULT_MAX_S;
    startedAt = deps.now();
    missed = 0;
    set({ ...IDLE, phase: 'live', view, src: streamPath(view), left_s: max_s, max_s });
    timers = [deps.every(() => void renew(), RENEW_MS), deps.every(tick, 1000)];
  };

  const busy = () => state.phase === 'starting' || state.phase === 'live';

  return {
    state: () => state,
    start,
    stop: () => {
      if (state.phase === 'live') finish(ended(END.stopped), true);
      else if (state.phase === 'starting') finish(IDLE, false);
    },
    pictureFailed: () => void pictureFailed(),
    hidden: (hidden) => {
      cancelHidden?.();
      cancelHidden = null;
      if (!hidden) return;
      cancelHidden = deps.after(() => {
        cancelHidden = null;
        if (busy()) finish(ended(END.hidden), true, true);
      }, HIDDEN_MS);
    },
    leave: () => {
      cancelHidden?.();
      cancelHidden = null;
      if (busy()) finish(IDLE, true, true);
      else if (state.phase === 'ended') set(IDLE);
    },
  };
}
