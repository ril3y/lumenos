// Owner-readable text for the Look in view. Pure, with no imports (tests/camera-look-in.test.mjs).

/** Always on screen, in every state. */
export const SIGN_RULE =
  'While you look in, the Mirror shows “Camera is being viewed”. This cannot be turned off.';

export const STARTING = 'Turning the Mirror’s sign on…';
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
    'The Mirror’s screen is in its Sleep hours and stays off, so the camera stays off too.',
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

/** One sentence for why a view ended or did not start. `text` is the API client's own sentence. */
export function endedText(reason: string, text = '', max_s = 0): string {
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
