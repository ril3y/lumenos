// GET /owner/updates. Fixed root update jobs: no command, component or URL comes from this view.

export type UiUpdateState =
  | 'not-checked'
  | 'available'
  | 'up-to-date'
  | 'checking'
  | 'installing'
  | 'busy'
  | 'interrupted'
  | 'recovery-required'
  | 'failed'
  | 'rolled-back'
  | 'rollback-failed'
  | 'skip-known-bad'
  | (string & {});

export interface UiUpdateStatus {
  installed: string | null;
  available: string | null;
  has_update: boolean;
  can_install: boolean;
  can_check: boolean;
  channel?: string;
  /** Unix seconds, or null before the first check. */
  last_check: number | null;
  install_hours?: string | null;
  state: UiUpdateState;
}

export interface OsUpdateStatus {
  slot: string | null;
  version: string | null;
}

export interface UpdatesStatus {
  ui: UiUpdateStatus;
  os: OsUpdateStatus;
}

export type UpdateOp = 'check' | 'install';
