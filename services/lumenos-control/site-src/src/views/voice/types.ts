// The GET /owner/voice reply. Never a transcript, never the bridge token (token_set only).

export interface VoiceSettings {
  threshold: number;
  bridge_url: string | null;
  start_timeout_s: number;
  silence_ms: number;
}

export type VoiceRunState = 'armed' | 'starting' | 'off' | 'error';

export interface VoiceState {
  enabled: boolean;
  state: VoiceRunState;
  service: { mode?: string; active?: string; error?: string };
  microphone_allowed: boolean;
  configured: boolean;
  config_error: string | null;
  token_set: boolean;
  settings: VoiceSettings;
  defaults: VoiceSettings;
  limits: Record<'threshold' | 'start_timeout_s' | 'silence_ms', [number, number]>;
  last_wake_utc: number | null;
  last_result: 'answered' | 'error' | 'expired' | null;
  renderer_ack_fresh: boolean;
}

export function isVoiceState(value: unknown): value is VoiceState {
  const v = value as Partial<VoiceState> | null;
  return (
    !!v &&
    typeof v.enabled === 'boolean' &&
    typeof v.state === 'string' &&
    typeof v.microphone_allowed === 'boolean' &&
    typeof v.token_set === 'boolean' &&
    !!v.settings &&
    typeof v.settings.threshold === 'number' &&
    !!v.limits
  );
}
