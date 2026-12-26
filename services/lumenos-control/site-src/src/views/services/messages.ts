// Owner-readable text for service refusals and states, plus the fixed grouping of rows.
import { errorCode } from '../../api/client';
import type { ServiceChange, ServiceMode, ServiceRow, Sensor } from './types';

const CONFLICT =
  'Another motion detector is running or set to Automatic. Turn it Off before using this one.';

const ERRORS: Readonly<Record<string, string>> = {
  service_privacy_blocked:
    'Camera or microphone access is blocked. Allow it in Camera & microphone before starting this service.',
  service_not_configured: 'Complete this service’s local setup before turning it on.',
  service_registry_changed:
    'The service registration changed while you were confirming. Refresh, review it and try again.',
  service_conflict: CONFLICT,
  service_is_off: 'Choose Manual or Automatic before starting this service.',
  service_password_required:
    'Confirm your Mirror password before enabling a camera or microphone service.',
  service_registry_unavailable:
    'The service registry is unavailable. Nothing was changed. Ask the owner to check the installation.',
  service_unavailable:
    'Service control is unavailable. Refresh to check its actual state before retrying.',
  service_enable_failed_off:
    'Wake word could not start and was turned off. Its settings and token are still saved.',
  service_enable_cleanup_unconfirmed:
    'Wake word could not start and stopping it was not confirmed. Choose Off, then check its status.',
  service_runtime_check_failed:
    'Wake word is unavailable on this build: its runtime failed the self-check. Check Voice for details.',
  service_command_failed:
    'The service did not confirm the change. Refresh to check what is running before retrying.',
  service_start_unconfirmed: 'The service did not start. Refresh to check its status.',
  service_rate_limited: 'Too many changes. Wait one minute before trying again.',
  service_mode_unconfirmed: 'The start mode was not confirmed. Refresh before retrying.',
};

const UNKNOWN_SERVICE_ERROR =
  'Service control did not confirm the request. Refresh to check the actual state before retrying.';
const FALLBACK = 'The change was not confirmed. Refresh before retrying.';

export function serviceErrorMessage(error: unknown): string {
  const code = errorCode(error);
  const known = code ? ERRORS[code] : undefined;
  if (known) return known;
  if (code?.startsWith('service_')) return UNKNOWN_SERVICE_ERROR;
  return (error instanceof Error && error.message) || FALLBACK;
}

export interface GroupSpec {
  title: string;
  ids: readonly string[];
  note?: string;
}

/** Rows are shown in these groups; any other registered service goes under "Other". */
export const GROUPS: readonly GroupSpec[] = [
  { title: 'Presence', ids: ['presence-cam'] },
  { title: 'Display', ids: ['dim', 'lightsensor'] },
  { title: 'Voice', ids: ['wakeword'] },
];

export const MODES: readonly { value: ServiceMode; label: string }[] = [
  { value: 'off', label: 'Off' },
  { value: 'manual', label: 'Manual' },
  { value: 'automatic', label: 'Automatic' },
];

const BOOT_LABELS: Readonly<Record<string, string>> = {
  enabled: 'Yes',
  'enabled-runtime': 'This boot only',
  disabled: 'No',
  static: 'Managed by another service',
  masked: 'Blocked',
  indirect: 'Not directly',
  generated: 'System-managed',
};

export function bootLabel(enabled: string): string {
  return BOOT_LABELS[enabled] || 'Not confirmed';
}

export function sensorOf(row: ServiceRow): Sensor | null {
  if (row.uses.includes('camera')) return 'camera';
  if (row.uses.includes('microphone')) return 'microphone';
  return null;
}

/** True when the change could turn a service on (so a sensor service needs the password). */
export function turnsOn(body: ServiceChange): boolean {
  if ('action' in body) return body.action === 'start' || body.action === 'restart';
  return body.mode === 'manual' || body.mode === 'automatic';
}

export function isRunning(row: ServiceRow): boolean {
  return row.active === 'active';
}

/** The state chip: its text and data-state. */
export function stateChip(row: ServiceRow): { text: string; state: string } {
  if (!row.available) return { text: 'Unavailable', state: 'unknown' };
  if (isRunning(row)) return { text: 'Running', state: 'running' };
  if (row.active === 'failed') {
    return { text: 'Failed (exit ' + String(row.exit_code) + ')', state: 'failed' };
  }
  if (row.active === 'inactive') return { text: 'Stopped', state: 'stopped' };
  return { text: row.active, state: 'stopped' };
}

/** Rows that keep `row` from running: a conflicting service that is on in any way. */
export function blockersOf(row: ServiceRow, rows: readonly ServiceRow[]): ServiceRow[] {
  return rows.filter(
    (x) =>
      row.conflicts.includes(x.id) &&
      !(
        x.mode === 'off' &&
        ['inactive', 'failed'].includes(x.active) &&
        !['enabled', 'enabled-runtime'].includes(x.enabled)
      ),
  );
}

function blockerReason(row: ServiceRow): string {
  if (row.active === 'active') return ' is running';
  if (row.active === 'activating') return ' is starting';
  if (row.active === 'deactivating') return ' is stopping';
  if (!['inactive', 'failed'].includes(row.active)) return ' has not confirmed it is stopped';
  if (row.mode !== 'off') return ' is set to ' + row.mode;
  return ' is still set to start at boot';
}

export function conflictMessage(row: ServiceRow, rows: readonly ServiceRow[]): string {
  const blockers = blockersOf(row, rows);
  if (!blockers.length) return CONFLICT;
  return (
    'Only one motion detector can be on. ' +
    blockers.map((x) => x.name + blockerReason(x)).join(', ') +
    '. Turn ' +
    (blockers.length > 1 ? 'them' : 'it') +
    ' off first, then try again.'
  );
}
