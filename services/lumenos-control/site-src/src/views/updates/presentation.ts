// Plain presentation of root's facts, with no trust or update decisions.
export function offeredVersion(
  installed: string | null | undefined,
  available: string | null | undefined,
  newer: boolean | undefined,
  bad = false,
): string | null {
  if (!available) return null;
  if (newer) return available + (bad ? ' (failed earlier; not offered)' : '');
  if (!installed) return available + ' (installed version not recorded)';
  return available === installed ? 'Up to date' : available + ' (older than installed)';
}

export function componentVersion(name: string, version: string | null): string {
  if (version === null) return 'Not recorded';
  return name === 'kernel' ? version.replace(/\+build\.([1-9][0-9]*)$/, ' #$1') : version;
}

export function reconnectMessage(phase: string | undefined): string {
  return ['staged', 'rebooting', 'trial'].includes(phase ?? '')
    ? 'The Mirror is restarting. This page reconnects automatically; sign in again if prompted.'
    : 'Waiting for the system update status. The Mirror may be restarting; this page reconnects automatically.';
}

export function mayRestart(
  state: string | undefined,
  phase: string | undefined,
  stale = false,
): boolean {
  if (state === 'restart-needed') return false; // root reported the restart was refused
  if (state === 'installing' || state === 'rebooting') return true;
  return (
    !stale && ['downloading', 'verifying', 'staged', 'rebooting', 'trial'].includes(phase ?? '')
  );
}

interface BootBound {
  phase?: string;
  result?: string | null;
  this_boot?: boolean;
}

/** Root reported, this boot, that the restart into or out of a trial was refused or unconfirmed:
 * the owner must restart. Shown even while the boot is still being confirmed (not admitted). */
export function restartNeeded(progress: BootBound | null | undefined): boolean {
  return Boolean(
    progress &&
    progress.this_boot &&
    progress.result === 'reboot-refused' &&
    ['staged', 'trial'].includes(progress.phase ?? ''),
  );
}

/** Which headline the OS panel shows when this boot does not admit OS updates. */
export function unadmittedHeadline(
  state: string | undefined,
  reason: string | null | undefined,
): 'restart-needed' | 'failed' | 'confirming' | 'unavailable' {
  if (state === 'restart-needed') return 'restart-needed';
  if (state === 'failed') return 'failed';
  return reason === 'boot_check_pending' ? 'confirming' : 'unavailable';
}

export type UpdatesTab = 'ui' | 'os' | 'settings';

// 'busy' only means another update holds the shared lock: that tab is waiting, not working.
const WORKING = ['checking', 'installing', 'rebooting'];
const ATTENTION = [
  'restart-needed',
  'rolled-back',
  'rollback-failed',
  'failed',
  'interrupted',
  'recovery-required',
  'result-unconfirmed',
  'status-unavailable',
  'stale',
];

/** The marker after a tab's label, so nothing that needs the owner hides behind another tab. */
export function updatesTabNote(
  state: string | undefined,
  hasUpdate: boolean | undefined,
): string | undefined {
  if (WORKING.includes(state ?? '')) return 'working';
  if (ATTENTION.includes(state ?? '')) return 'needs attention';
  if (hasUpdate || state === 'available') return 'update';
  return undefined;
}

/** The tab shown first: whichever needs the owner most (system before display), else the display. */
export function defaultUpdatesTab(
  ui: { state?: string; has_update?: boolean } | null | undefined,
  os: { state?: string; has_update?: boolean } | null | undefined,
): UpdatesTab {
  const rank = (s?: { state?: string; has_update?: boolean } | null) => {
    const note = s ? updatesTabNote(s.state, s.has_update) : undefined;
    return note === 'working' ? 3 : note === 'needs attention' ? 2 : note === 'update' ? 1 : 0;
  };
  const system = rank(os);
  return system > 0 && system >= rank(ui) ? 'os' : 'ui'; // a tie goes to the system
}
