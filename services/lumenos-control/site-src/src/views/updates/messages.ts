// Owner-readable text for update states, phases and refusals.
import { errorCode } from '../../api/client';
import { mayRestart } from './presentation';
import type { OsUpdateStatus, UiUpdateStatus, UpdateProgress } from './types';

export const STATE_LABELS: Readonly<Record<string, string>> = {
  'not-checked': 'Not checked yet',
  available: 'Update available',
  'up-to-date': 'Up to date',
  checking: 'Checking the signed channel…',
  installing: 'Installing and checking the display…',
  busy: 'Another updater is running',
  'busy-refused': 'Another update was running; nothing was changed. Try again.',
  interrupted: 'Previous update interrupted',
  'recovery-required': 'An interrupted update needs recovery',
  failed: 'Last update operation failed',
  'rolled-back': 'Update failed; previous UI restored',
  'rollback-failed': 'UI rollback needs attention',
  'skip-known-bad': 'This release failed earlier; waiting for a newer release',
};

export const OS_STATE_LABELS: Readonly<Record<string, string>> = {
  unavailable: 'Not available on this install layout',
  'status-unavailable': 'System update status is unavailable',
  'not-checked': 'Not checked yet',
  available: 'Update available',
  'up-to-date': 'Up to date',
  checking: 'Checking the signed channel…',
  installing: 'Installing the system update…',
  busy: 'An updater is running',
  'busy-refused': 'Another update was running; nothing was changed. Try again.',
  'result-unconfirmed': 'The last request finished, but its result was not recorded',
  stale: 'The last update step did not finish',
  rebooting: 'Restarting into the new system…',
  'restart-needed': 'The Mirror could not restart by itself. Restart it to continue the update.',
  committed: 'Update installed',
  'rolled-back': 'Update rolled back',
  failed: 'Last update operation failed',
  interrupted: 'Previous update interrupted',
  'known-bad': 'This release failed earlier; waiting for a newer release',
};

/** Why OS updates are not offered on this boot (os.reason). */
export const OS_REASONS: Readonly<Record<string, string>> = {
  single_root:
    'This Mirror was installed with the single-system layout. System updates over Wi-Fi need the A/B layout; reinstall with lemonshatter to get it. Mirror software updates still work.',
  layout_unknown: 'This system reports an install layout this page does not know.',
  layout_unverified: 'The Mirror could not confirm its A/B system layout on this boot.',
  updater_missing: 'The system updater is not installed on this Mirror.',
  updater_mismatch: 'The system updater does not match this control software.',
  update_policy_failed:
    'Updates are paused. A file that keeps updates safe on this Mirror doesn’t match a known version. Nothing was changed. Restarting the Mirror may clear it; if it doesn’t, it needs a repair over SSH.',
  boot_check_pending:
    'The Mirror is still confirming this boot is healthy. System updates are offered once that check finishes.',
};

/** Plain words for the updater phase (the status document's `phase`). */
export const PHASE_LABELS: Readonly<Record<string, string>> = {
  idle: 'Idle',
  checking: 'Checking the signed channel',
  available: 'Update available',
  up_to_date: 'Up to date',
  downloading: 'Downloading',
  verifying: 'Verifying every file',
  staged: 'Ready to restart',
  rebooting: 'Restarting the Mirror',
  trial: 'Trying the new version',
  committed: 'New version kept',
  failed: 'Stopped',
  rolled_back: 'Rolled back',
};

/** Component names in a release's "What's updating" list. */
export const COMPONENT_LABELS: Readonly<Record<string, string>> = {
  kernel: 'Kernel',
  rootfs: 'System',
  ui: 'Display software',
  gpu: 'Graphics driver',
};

/** States during which an updater is running: the view re-reads every 2 s. */
export const RUNNING_STATES: readonly string[] = ['checking', 'installing', 'busy'];
export const OS_RUNNING_STATES: readonly string[] = ['checking', 'installing', 'busy', 'rebooting'];
const ACTIVE_PHASES: readonly string[] = [
  'checking',
  'downloading',
  'verifying',
  'staged',
  'rebooting',
  'trial',
];

function working(progress: UpdateProgress | null | undefined): boolean {
  return Boolean(progress && !progress.stale && ACTIVE_PHASES.includes(progress.phase));
}

/** Keep polling: a job or updater runs, or a document shows a phase still moving. */
export function updatesRunning(ui: UiUpdateStatus, os: OsUpdateStatus): boolean {
  return (
    RUNNING_STATES.includes(ui.state) ||
    OS_RUNNING_STATES.includes(os.state ?? '') ||
    working(ui.progress) ||
    working(os.progress)
  );
}

/** The Mirror is about to restart (or is restarting) for an OS update: a lost connection is expected. */
export function expectsRestart(os: OsUpdateStatus | undefined): boolean {
  return mayRestart(os?.state, os?.progress?.phase, os?.progress?.stale);
}

const ERRORS: Readonly<Record<string, string>> = {
  update_rate_limited: 'Too many update requests. Wait one minute and try again.',
  update_busy: 'An updater is already running. Wait for it to finish.',
  update_not_available: 'No newer eligible release is available. Check again.',
  update_layout_not_admitted: 'System updates are not available on this boot.',
  update_status_unavailable: 'System update status is unavailable. Refresh before retrying.',
  update_unavailable: 'Update control is unavailable. Refresh before retrying.',
  update_command_failed: 'The update was not confirmed. Refresh to check the installed version.',
};

export function updateErrorMessage(error: unknown): string {
  const code = errorCode(error);
  return (code && ERRORS[code]) || 'Could not confirm update status. Refresh before retrying.';
}

/** Unix seconds as local date and time. */
export function checkedAt(value: number | null | undefined): string {
  return typeof value === 'number' ? new Date(value * 1000).toLocaleString() : 'Not checked yet';
}

/** Bytes as MB with one decimal (GB above 1000 MB). */
export function formatBytes(value: number): string {
  const mb = value / 1e6;
  return mb >= 1000 ? (mb / 1000).toFixed(2) + ' GB' : mb.toFixed(1) + ' MB';
}

/** "Checked 14:05" today, "Checked Dec 28" before, for a tile; checkedAt has the full time. */
export function checkedShort(value: number | null | undefined): string {
  if (typeof value !== 'number') return 'Not checked yet';
  const when = new Date(value * 1000);
  const today = when.toDateString() === new Date().toDateString();
  return (
    'Checked ' +
    (today
      ? when.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
      : when.toLocaleDateString([], { month: 'short', day: 'numeric' }))
  );
}

/** Beside an offered system install: what the restart does and how it undoes itself. */
export function restartNote(current: string | null | undefined): string {
  return (
    "Restarts once. If the new version doesn't start, the Mirror goes back to " +
    (current ?? 'the current system') +
    ' by itself.'
  );
}

/** Admission is not hardware qualification: short beside the tiles, in full in the details. */
export const QUALIFICATION_SHORT =
  'Hardware qualification is not recorded. Install only if you can recover the Mirror with lemonshatter.';
export const QUALIFICATION_FULL =
  'Hardware qualification is not recorded: this software has no reviewed confirmation of trial-boot writes and automatic rollback on hardware. Install only if you can recover the Mirror with lemonshatter.';
