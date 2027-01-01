// Shapes of the shared owner API replies. View-specific replies live with their view.

export type Scope = 'cards:write' | 'state:read' | (string & {});

export interface AgentKey {
  id: string;
  name: string;
  scopes: Scope[];
  /** Unix seconds. */
  created: number;
  last_used: number | null;
  expires_at: number | null;
}

export interface OwnerSettings {
  units: 'F' | 'C';
  idleSleepSec: number;
  textScale?: number;
}

export interface ShowingMessage {
  title?: string;
  type: string;
  placement: string;
  publisher: string;
  remaining_s: number;
}

/** The renderer's software heartbeat: not proof the glass is awake or that anyone sees it. */
export interface FaceSummary {
  connected?: boolean;
  showing?: ShowingMessage[];
}

/** Root presence evidence: freshness of the sensor and seconds since the last motion. */
export interface PresenceReading {
  status: 'fresh' | 'stale' | 'unavailable';
  reading_age_s: number | null;
  motion_age_s: number | null;
}

/** GET /owner/state. */
export interface OwnerState {
  csrf: string;
  revision: number;
  settings: OwnerSettings;
  keys: AgentKey[];
  api_url: string;
  certificate_sha256?: string | null;
  capabilities?: Record<string, unknown>;
  face?: FaceSummary | null;
  presence?: PresenceReading;
  /** The indicator's consent authority: false for asleep or unknown. */
  display_awake?: boolean;
  /** The face Sleep window has the screen off right now (absent on an older Mirror). */
  display_sleep_hours?: boolean;
}

/** POST /owner/login. */
export interface LoginResult {
  csrf: string;
}
