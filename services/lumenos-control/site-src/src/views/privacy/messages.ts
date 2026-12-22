// Owner-readable text for privacy refusals.

const ERRORS: Readonly<Record<string, string>> = {
  privacy_lock_untrusted:
    'Service control state could not be trusted. Access was blocked if possible; stopping ' +
    'consumers is not confirmed. Refresh and ask the administrator to repair the control state.',
  privacy_audit_unavailable:
    'The change could not be recorded. Blocking was still attempted if requested. Refresh to ' +
    'check the actual state before retrying.',
  privacy_stop_incomplete:
    'Access is blocked for future starts, but stopping every consumer was not confirmed. Keep ' +
    'this page open, refresh, then retry Off.',
  privacy_password_required: 'Enter your Mirror password to allow access.',
  privacy_microphone_blocked: 'Allow microphone access before changing its gain or testing it.',
  privacy_meter_unavailable:
    'The microphone test needs the protected on-screen indicator. It is not ready on this build.',
  privacy_gain_unavailable: 'This build does not expose an adjustable microphone input gain.',
  privacy_unavailable:
    'Privacy controls are unavailable. Refresh to check the actual state before retrying.',
  service_rate_limited: 'Too many changes. Wait one minute, then retry.',
};

const FALLBACK = 'The change was not confirmed. Refresh before retrying.';

/** The privacy text for a code, else the error's own message, else a generic fallback. */
export function privacyErrorMessage(error: unknown): string {
  const e = error as { code?: unknown; message?: unknown } | null;
  const code = typeof e?.code === 'string' ? e.code : '';
  const message = typeof e?.message === 'string' ? e.message : '';
  return ERRORS[code] || message || FALLBACK;
}

export const SENSOR_TITLES = { camera: 'Camera', microphone: 'Microphone' } as const;
