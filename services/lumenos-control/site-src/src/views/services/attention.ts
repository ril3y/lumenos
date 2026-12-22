// The one-line note under a service's description: why it cannot run, or a mismatch to fix.
import type { ServiceChange, ServiceRow } from './types';

export interface Attention {
  text: string;
  /** A button that reconciles the mismatch: its label and the change it sends. */
  fix?: { label: string; body: ServiceChange };
  /** A link to another view. */
  link?: { label: string; href: string };
  /** Informational only (.svc-note instead of .svc-warning). */
  quiet?: boolean;
}

const RUNNING_STATES = ['active', 'activating', 'deactivating'];

export function attention(row: ServiceRow, rows: readonly ServiceRow[]): Attention | null {
  const blocked = row.privacy_blocked?.length ? row.privacy_blocked.join(' and ') : '';
  if (!row.available) return { text: 'Not installed on this Mirror.' };
  if (row.inconsistent) {
    const bootOff =
      row.enabled === 'enabled' && !row.requires_ok && ['inactive', 'failed'].includes(row.active);
    if (bootOff) {
      return {
        text:
          'Set to start at boot but switched off here.' +
          (blocked ? ' Allow ' + blocked + ' access first to use it.' : ''),
        fix: { label: 'Turn off at boot', body: { mode: 'off' } },
      };
    }
    if (!row.requires_ok && RUNNING_STATES.includes(row.active)) {
      return {
        text: 'Still running although it is switched off.',
        fix: { label: 'Stop it', body: { action: 'stop' } },
      };
    }
    return {
      text: 'Its settings and running state do not match.',
      fix: { label: 'Turn off', body: { mode: 'off' } },
    };
  }
  if (blocked) {
    return {
      text: blocked.charAt(0).toUpperCase() + blocked.slice(1) + ' access is off.',
      link: { label: 'Allow in Camera & microphone', href: '#privacy' },
    };
  }
  if (row.configured === false) return { text: 'Needs local setup before it can turn on.' };
  const rival = rows.find(
    (x) => row.conflicts.includes(x.id) && (x.active === 'active' || x.mode === 'automatic'),
  );
  if (rival && row.mode === 'off') {
    return { text: rival.name + ' is the motion detector in use.', quiet: true };
  }
  return null;
}
