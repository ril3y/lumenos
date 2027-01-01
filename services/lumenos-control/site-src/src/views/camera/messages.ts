// Owner-readable text for the Look in view. Pure, with no imports (tests/camera-look-in.test.mjs).

/** Always on screen, in every state. */
export const SIGN_RULE =
  'While you look in, the Mirror shows “Camera is being viewed”. If its screen is off or asleep, it wakes to show the sign. This cannot be turned off.';

export const STARTING = 'Turning the Mirror’s sign on…';
/** The sign is on a lit screen within about a second; longer means the screen has to come on first. */
export const WAKING = 'Waking the Mirror’s screen to show its sign…';
export const WAKING_AFTER_MS = 2000;

/** Beside the button, before a start, while the Mirror says its screen is in its Sleep hours. */
export const ASLEEP_NOTICE =
  'The Mirror’s screen is asleep. Looking in wakes it to show its sign, and it goes back to sleep when you stop.';

/**
 * What the page says while a start has been waiting `waited_ms` for the Mirror's sign.
 * `asleep`: the Mirror said its screen was asleep when Look in was pressed.
 */
export function startingText(waited_ms: number, asleep = false): string {
  return asleep || waited_ms >= WAKING_AFTER_MS ? WAKING : STARTING;
}

/** /owner/state's display_sleep_hours: exactly true, else not known asleep (older Mirror, bad reply). */
export function saysAsleep(state: unknown): boolean {
  return (
    !!state &&
    typeof state === 'object' &&
    (state as { display_sleep_hours?: unknown }).display_sleep_hours === true
  );
}
export const LIVE = 'You are looking in. The Mirror is showing its sign.';
export const IDLE_TEXT = 'See what the Mirror’s camera sees right now.';
export const NOT_SAVED = 'Nothing is saved, and there is no sound.';
export const PICTURE_ALT = 'Live picture from the Mirror’s camera';

const LOST =
  'The view ended. The Mirror stops sending pictures whenever its sign is not on screen.';

const REASONS: Readonly<Record<string, string>> = {
  // Refusals from POST /owner/camera/view.
  privacy_camera_blocked: 'The camera is turned off in Privacy, so nobody can look in.',
  camera_sign_not_visible:
    'The Mirror could not show its sign, so the camera stayed off. Try again.',
  display_asleep:
    'The Mirror’s screen did not come on to show its sign, so the camera stayed off. Try again.',
  camera_unavailable: 'The camera is not answering. Try again in a moment.',
  camera_view_busy:
    'Someone is already looking in, or the last view is still closing. Try again in a few seconds.',
  camera_view_gone: LOST,
  // Ends this page decides.
  stopped: 'You stopped looking in.',
  lost: LOST,
  hidden: 'The view stopped because this page was no longer on screen.',
  failed: 'The Mirror did not answer, so the camera stayed off. Try again.',
};

// Why the Mirror ended a view that was live (the `reason` of its answer, see camera_view.py).
const PICTURE_LOST = 'The live picture stopped reaching this page, so the view ended.';
const VIEW_ENDED: Readonly<Record<string, string>> = {
  privacy_camera_blocked: 'The camera was turned off in Privacy, so the view ended.',
  display_asleep: 'The Mirror could no longer confirm its screen was on, so the view ended.',
  camera_sign_not_visible: 'The Mirror could not keep its sign on screen, so the view ended.',
  camera_unavailable: 'The camera stopped answering, so the view ended.',
  session_ended: 'You were signed out, so the view ended.',
  stopped: 'Looking in was stopped from another place.',
  lease_lapsed: 'This page lost touch with the Mirror for a few seconds, so the view ended.',
  stream_disconnected: PICTURE_LOST,
  stream_stalled: PICTURE_LOST,
  stream_not_attached: PICTURE_LOST,
};

/** One sentence for why a view ended or did not start. `text` is the API client's own sentence. */
export function endedText(reason: string, text = '', max_s = 0): string {
  if (reason.startsWith('ended:')) {
    const why = reason.slice('ended:'.length);
    return why === 'max_time' ? endedText('time_up', '', max_s) : VIEW_ENDED[why] || LOST;
  }
  if (reason === 'time_up') {
    const minutes = Math.round(max_s / 60);
    return minutes >= 1
      ? 'Looking in stops by itself after ' +
          minutes +
          (minutes === 1 ? ' minute.' : ' minutes.') +
          ' Look in again to keep watching.'
      : 'Looking in stops by itself after a while. Look in again to keep watching.';
  }
  return REASONS[reason] || text || REASONS.failed || '';
}

/** "9:42" */
export function clockText(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}

/** "9:42 left of 10 minutes" */
export function timeLeftText(left_s: number, max_s: number): string {
  const minutes = Math.round(max_s / 60);
  const of = minutes >= 1 ? ' of ' + minutes + (minutes === 1 ? ' minute' : ' minutes') : '';
  return clockText(left_s) + ' left' + of;
}
