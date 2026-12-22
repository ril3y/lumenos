// Owner-readable text for update states and refusals.
import { errorCode } from '../../api/client';

export const STATE_LABELS: Readonly<Record<string, string>> = {
  'not-checked': 'Not checked yet',
  available: 'Update available',
  'up-to-date': 'Up to date',
  checking: 'Checking the signed channel…',
  installing: 'Installing and checking the display…',
  busy: 'Another updater is running',
  interrupted: 'Previous update interrupted',
  'recovery-required': 'An interrupted update needs recovery',
  failed: 'Last update operation failed',
  'rolled-back': 'Update failed; previous UI restored',
  'rollback-failed': 'UI rollback needs attention',
  'skip-known-bad': 'This release failed earlier; waiting for a newer release',
};

/** States during which an updater is running: the view re-reads every 2 s. */
export const RUNNING_STATES: readonly string[] = ['checking', 'installing', 'busy'];

const ERRORS: Readonly<Record<string, string>> = {
  update_rate_limited: 'Too many update requests. Wait one minute and try again.',
  update_busy: 'An updater is already running. Wait for it to finish.',
  update_not_available: 'No newer eligible UI release is available. Check again.',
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
