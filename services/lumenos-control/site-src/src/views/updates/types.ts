// GET /owner/updates. Fixed root update jobs: no command, unit, component or URL comes from this
// view. Every text field below is plain text from a signed channel or root: render it as text.

export type UiUpdateState =
  | 'not-checked'
  | 'available'
  | 'up-to-date'
  | 'checking'
  | 'installing'
  | 'busy'
  | 'busy-refused'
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
  | 'busy-refused'
  | 'result-unconfirmed'
  | 'stale'
  | 'rebooting'
  | 'restart-needed'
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

/** The updater's status document, re-validated by root, plus root's judgements. */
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
  downloaded_bytes?: number | null;
  reused_bytes?: number | null;
  transfer_phase?: 'preparing' | 'downloading' | 'reusing' | 'verifying' | 'fallback' | null;
  fallback_reason?: string | null;
  policy_fault?: { reason: 'update_policy_failed'; detail: string } | null;
  last_error: string | null;
  last_check: number | null;
  updated_at: number | null;
  /** Written during this boot (root compares kernel boot ids, not clocks). */
  this_boot: boolean;
  /** An in-progress phase that no updater is working on: it will not finish by itself. */
  stale: boolean;
  /** job: written by the job in `job`; other: by a later run (timer, boot check) or no job. */
  operation: 'job' | 'other';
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
  /** null when root could not read the status document, or it predates the latest job. */
  progress?: UpdateProgress | null;
  /** A document was read but belongs to an earlier run than the latest job: not shown. */
  progress_withheld?: boolean;
}

export interface OsUpdateStatus {
  layout?: 'ab-1' | 'single-root' | 'unknown' | (string & {});
  /** Root's verdict for this boot: the A/B layout is confirmed, so an OS update may be offered. */
  admitted?: boolean;
  /** Admission is not hardware qualification: false until trial writes and rollback pass
   * hardware tests. Say so wherever an OS install is offered. */
  hardware_qualified?: boolean;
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
  progress_withheld?: boolean;
}

export interface UpdatesStatus {
  ui: UiUpdateStatus;
  os: OsUpdateStatus;
}

export type UpdateOp = 'check' | 'install' | 'os-check' | 'os-install';
