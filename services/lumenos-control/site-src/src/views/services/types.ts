// GET /owner/services and POST /owner/services/<id>. Fixed registry rows from the server; this
// view never sends a unit name or command, only a mode or a start/stop/restart action.

export type ServiceMode = 'off' | 'manual' | 'automatic';

/** systemd ActiveState as reported by the server. */
export type ActiveState =
  'active' | 'activating' | 'deactivating' | 'inactive' | 'failed' | (string & {});

export interface ServiceRow {
  id: string;
  name: string;
  description: string;
  uses: string[];
  conflicts: string[];
  mode: ServiceMode;
  active: ActiveState;
  exit_code?: string | number;
  /** systemd UnitFileState: enabled, disabled, static, masked… */
  enabled: string;
  /** The service's "switched on here" marker is present. */
  requires_ok: boolean;
  available: boolean;
  since?: string;
  inconsistent: boolean;
  privacy_blocked?: string[];
  configured?: boolean;
  error?: string;
  presence_status?: string;
}

export interface ServicesReply {
  services: ServiceRow[];
  presence?: { status: string };
}

export type ServiceAction = 'start' | 'stop' | 'restart';

/** One change: either a start mode or an action. */
export type ServiceChange = { mode: ServiceMode } | { action: ServiceAction };

/** Run a change on a row; `verb` labels the password dialog's confirm button. */
export type ChangeFn = (row: ServiceRow, body: ServiceChange, verb: string) => void;

export type Sensor = 'camera' | 'microphone';
