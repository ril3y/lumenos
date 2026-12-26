// Owner-readable text for Voice refusals and states.
import type { VoiceRunState, VoiceState } from './types';

const ERRORS: Readonly<Record<string, string>> = {
  service_enable_failed_off:
    'Hey Lumen could not start and has been turned off. Its settings and token are still saved.',
  service_enable_cleanup_unconfirmed:
    'Hey Lumen could not start, and stopping it was not confirmed. Check its status and use Stop Hey Lumen or Off in Services.',
  service_runtime_check_failed: 'The change was not applied. See the voice runtime status below.',
  voice_microphone_blocked:
    'The microphone is blocked. Allow it in Camera & microphone, then turn Hey Lumen on.',
  voice_threshold_invalid: 'Choose a sensitivity between the limits shown.',
  voice_timing_invalid: 'Choose a start wait and end-of-speech pause between the limits shown.',
  voice_bridge_required: 'Enter the agent (voice bridge) address.',
  voice_bridge_invalid:
    'The agent address must look like https://192.168.1.20:8765/voice, with no user name or query.',
  voice_bridge_ip_required:
    'Use the agent computer’s IP address, not a host name. The wake word service may reach only that address.',
  voice_bridge_plaintext_lan_only:
    'Plain http is allowed only to an address on your home network. Use https for anything else.',
  voice_token_invalid: 'The token must be 8 to 512 characters with no spaces.',
  voice_config_invalid:
    'The wake word service refused these settings. Check the values; this Mirror’s wake word component may be older than this page.',
  voice_service_unavailable: 'The wake word service is not installed on this Mirror.',
  voice_unavailable: 'Voice settings are unavailable. Refresh to check the actual state.',
  service_privacy_blocked: 'The microphone is blocked. Allow it in Camera & microphone first.',
  service_not_configured: 'The wake word settings were not saved. Refresh and try again.',
  service_start_unconfirmed:
    'Hey Lumen was switched on but did not report running. Refresh in a few seconds; if it stays off, check that the Mirror face is showing.',
  service_stop_unconfirmed: 'Stopping Hey Lumen was not confirmed. Refresh, then retry Turn off.',
  service_rate_limited: 'Too many changes. Wait one minute, then retry.',
};

const FALLBACK = 'The change was not confirmed. Refresh before retrying.';

export function voiceErrorMessage(error: unknown): string {
  const e = error as { code?: unknown; message?: unknown } | null;
  const code = typeof e?.code === 'string' ? e.code : '';
  const message = typeof e?.message === 'string' ? e.message : '';
  return ERRORS[code] || message || FALLBACK;
}

export const STATE_TEXT: Readonly<Record<VoiceRunState, string>> = {
  armed: 'Listening for “Hey Lumen”',
  starting: 'Waiting for the Mirror’s microphone sign',
  paused: 'Paused',
  off: 'Off',
  error: 'Not working',
};

export function resultText(value: VoiceState): string {
  if (value.last_wake_utc === null) return 'Not woken since the Mirror started.';
  const when = new Date(value.last_wake_utc * 1000).toLocaleString();
  const outcome =
    value.last_result === 'answered'
      ? 'the agent answered'
      : value.last_result === 'error'
        ? 'it did not finish'
        : value.last_result === 'expired'
          ? 'it timed out'
          : 'in progress';
  return 'Last woken ' + when + ' — ' + outcome + '.';
}

/** Offer Stop (and apply settings to the running unit) independently of boot mode. */
export function voiceMayBeOn(value: VoiceState): boolean {
  return (
    value.enabled ||
    ['active', 'activating', 'reloading', 'deactivating'].includes(value.service.active ?? '') ||
    value.service.mode === 'unknown'
  );
}

export function confirmedVoiceText(value: VoiceState): string {
  if (value.state === 'armed') return 'Hey Lumen is listening for the wake word.';
  if (value.state === 'paused') return 'Hey Lumen is enabled but paused. See its status below.';
  if (value.state === 'starting') return 'Hey Lumen is waiting for the Mirror’s microphone sign.';
  if (value.state === 'off') return 'Hey Lumen is off.';
  return 'Hey Lumen could not start. See its status below.';
}
