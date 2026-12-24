// GET /owner/updates. Fixed root update jobs: no command, unit, component or URL comes from this
// view. Every text field below is plain text from a signed channel or root: render it as text.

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

export type OsUpdateState =
  | 'unavailable'
  | 'status-unavailable'
  | 'not-checked'
  | 'available'
  | 'up-to-date'
  | 'checking'
  | 'installing'
  | 'busy'
  | 'stale'
  | 'rebooting'
  | 'committed'
  | 'rolled-back'
  | 'failed'
  | 'interrupted'
  | 'known-bad'
  | (string & {});

export type UpdatePhase =
  | 'idle'
  | 'checking'
  | 'available'
  | 'up_to_date'
  | 'downloading'
  | 'verifying'
  | 'staged'
  | 'rebooting'
  | 'trial'
  | 'committed'
  | 'failed'
  | 'rolled_back'
  | (string & {});

export interface ReleaseNotes {
  title: string;
  items: string[];
}

export interface ComponentChange {
  name: string;
  /** null when the installed side is unknown. */
  from: string | null;
  to: string;
}

/** The updater's status document, re-validated by root, plus two root judgements. */
export interface UpdateProgress {
  component: 'ui' | 'os';
  phase: UpdatePhase;
  result: string | null;
  current: string | null;
  available: string | null;
  known_bad: boolean;
  notes: ReleaseNotes | null;
  installed_notes: ReleaseNotes | null;
  components: ComponentChange[];
  file: string | null;
  bytes_done: number | null;
  bytes_total: number | null;
  last_error: string | null;
  last_check: number | null;
  updated_at: number | null;
  /** Written since this boot. */
  this_boot: boolean;
  /** An in-progress phase that no updater is working on: it will not finish by itself. */
  stale: boolean;
}

export interface UpdateJob {
  id: string;
  op: UpdateOp;
  phase: 'queued' | 'running' | 'done' | 'failed';
  outcome: string | null;
}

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
  job?: UpdateJob | null;
  /** null when root could not read the status document. */
  progress?: UpdateProgress | null;
}

export interface OsUpdateStatus {
  layout?: 'ab-1' | 'single-root' | 'unknown' | (string & {});
  /** Root's verdict for this boot: an OS update may be installed on this install layout. */
  qualified?: boolean;
  reason?: string | null;
  slot: string | null;
  version: string | null;
  installed?: string | null;
  available?: string | null;
  has_update?: boolean;
  can_check?: boolean;
  can_install?: boolean;
  channel?: string | null;
  last_check?: number | null;
  state?: OsUpdateState;
  job?: UpdateJob | null;
  progress?: UpdateProgress | null;
  booted_at?: number;
}

export interface UpdatesStatus {
  ui: UiUpdateStatus;
  os: OsUpdateStatus;
}

export type UpdateOp = 'check' | 'install' | 'os-check' | 'os-install';
