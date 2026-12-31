// Owner-readable text for the Apps view: refusals, app states and capabilities in plain words.
import type { AppLimits, AppStatus, MediaKind, Surface } from './types';

const ERRORS: Readonly<Record<string, string>> = {
  app_not_granted: 'This app is not allowed to do that. Open it and choose Allow first.',
  app_surface_invalid: 'That playback mode is not available for this clip.',
  app_args_invalid: 'That playback request is not supported. Use the app’s sound controls.',
  app_not_found: 'That app is no longer installed. Refresh to see the current list.',
  app_media_refused:
    'The Mirror refused this clip. It no longer matches the installed app; remove the app and install it again.',
  app_capability_unavailable:
    'This Mirror cannot do what the app asks yet. Check Updates for newer software.',
  app_grant_missing:
    'You did not allow that when you turned this app on. Turn it off, then allow it again with that box ticked.',
  app_consent_dependency:
    'One ticked item needs another one ticked too (for example, full screen without a sign needs full screen).',
  app_consent_invalid: 'The app changed since you looked. Refresh, then review what it asks.',
  apps_password_required: 'Enter your Mirror password to allow those items.',
  app_grant_revision_changed:
    'The app changed since you looked. Review what it asks, then allow it again.',
  app_card_not_visible:
    'The Mirror did not confirm its “playing” card on screen, so it played nothing. Make sure the Mirror is showing its face, then try again.',
  display_not_awake:
    'The Mirror’s screen is asleep, and it never plays without showing what is playing. Wake it, then try again.',
  app_stage_unavailable: 'Full-screen video on the Mirror is not ready yet. Sounds work now.',
  app_stop_unconfirmed:
    'The Mirror could not confirm the clip stopped. The app is turned off and nothing new will play until it has.',
  media_unretired:
    'The last clip has not confirmed it stopped, so nothing new will play yet. Try again in a moment.',
  app_action_expired: 'That took too long, or something changed. Try again.',
  app_action_invalid: 'That request was already used or does not match. Try again.',
  app_not_installed: 'That app is no longer installed. Refresh to see the current list.',
  app_grant_stale: 'The app changed since you looked. Review what it asks, then allow it again.',
  app_publisher_changed:
    'This update comes from a different publisher than the app you installed, so the Mirror refused it.',
  apps_storage_full: 'There is not enough room on the Mirror for this app.',
  media_busy: 'Something else is already playing on the Mirror. Stop it first, then try again.',
  media_unavailable: 'The Mirror’s player is not available right now. Try again in a moment.',
  store_unavailable:
    'The app store could not be reached. Check the Mirror’s internet connection, then check the store again.',
  store_signature_invalid:
    'The app store’s list failed its signature check, so the Mirror trusted none of it. Try again later.',
  audit_unavailable:
    'The Mirror could not write its activity log, so it did nothing. Try again; if this keeps happening, the Mirror may be out of space.',
};

const FALLBACK = 'The Mirror did not confirm this. Refresh to check the current state.';

/** Text for a refused request or a stored error code. */
export function appsErrorMessage(error: unknown): string {
  const e = error as { code?: unknown; message?: unknown } | null;
  const code = typeof e?.code === 'string' ? e.code : '';
  const message = typeof e?.message === 'string' ? e.message : '';
  return ERRORS[code] || message || FALLBACK;
}

/** Text for the store's own `error` code (not a thrown error). */
export function storeErrorText(code: string): string {
  return ERRORS[code] || 'The last store check did not finish.';
}

export const STATUS_TEXT: Readonly<Record<AppStatus, string>> = {
  pending_consent: 'Waiting for your OK',
  granted: 'On',
  revoked: 'Turned off',
};

/** Chip data-state for each app status (see the .chip variants). */
export const STATUS_CHIP: Readonly<Record<AppStatus, string>> = {
  pending_consent: 'pending',
  granted: 'on',
  revoked: 'off',
};

/** One line per capability for the consent card. */
export function capabilitySentence(capability: string, limits: AppLimits): string {
  switch (capability) {
    case 'display:card':
      return 'Show messages on the Mirror';
    case 'display:stage':
      return typeof limits.stageMaxS === 'number'
        ? 'Take over the whole Mirror screen for up to ' + limits.stageMaxS + ' seconds'
        : 'Take over the whole Mirror screen for a short time';
    case 'media:play':
      return 'Play its sounds and videos on the Mirror';
    case 'panel':
      return 'Add a control tab here';
    default:
      return 'Use “' + capability + '”, which this page cannot describe yet';
  }
}

/** Tier-3 consent items (display:stage, camera, exceptions): fixed platform wording, version 1 (server
 * CONSENT_WORDING). Each is its own checkbox; any ticked item needs the Mirror password. */
/** The consent wording version consentItemSentence renders. Sent with every sensitive approval; the Mirror
 * refuses any but its own version, so change this together with the server's CONSENT_WORDING and the copy. */
export const CONSENT_WORDING = 1;

export const TIER3_CAPABILITIES: readonly string[] = [
  'display:stage',
  'camera:preview',
  'camera:record',
];

export function consentItemSentence(item: string, title: string, limits: AppLimits): string {
  switch (item) {
    case 'display:stage':
      return capabilitySentence(item, limits);
    case 'camera:preview':
      return 'Show you a live view from the Mirror camera on this page';
    case 'camera:record':
      return typeof limits.recordMaxS === 'number'
        ? 'Record clips up to ' +
            limits.recordMaxS +
            ' seconds with the Mirror camera, kept on the Mirror'
        : 'Record short clips with the Mirror camera, kept on the Mirror';
    case 'stage-without-card':
      return 'Fill the screen without a sign saying ' + title + ' is playing';
    case 'sound-without-card':
      return 'Play sounds without a sign on the Mirror saying ' + title + ' is playing';
    case 'camera-without-indicator':
      return 'Use the camera with no sign on the Mirror, even while the screen is off';
    default:
      return 'Use “' + item + '”, which this page cannot describe yet';
  }
}

/** A short chip label per capability for store listings. */
export function capabilityChip(capability: string): string {
  switch (capability) {
    case 'display:card':
      return 'Messages';
    case 'display:stage':
      return 'Full screen';
    case 'media:play':
      return 'Sounds & videos';
    case 'panel':
      return 'Control tab';
    default:
      return capability;
  }
}

export const KIND_TEXT: Readonly<Record<MediaKind, string>> = { audio: 'Sound', video: 'Video' };
export const SURFACE_TEXT: Readonly<Record<Surface, string>> = {
  audio: 'Sound',
  stage: 'Full screen',
};

/** "7 s" or "1:05". */
export function durationText(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return s + ' s';
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}

export function checkedText(utc: string | null): string {
  if (!utc) return 'Not checked yet.';
  const when = new Date(utc);
  if (Number.isNaN(when.getTime())) return 'Not checked yet.';
  return 'Checked ' + when.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) + '.';
}
