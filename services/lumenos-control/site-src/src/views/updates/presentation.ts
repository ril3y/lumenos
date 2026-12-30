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
): 'restart-needed' | 'confirming' | 'unavailable' {
  if (state === 'restart-needed') return 'restart-needed';
  return reason === 'boot_check_pending' ? 'confirming' : 'unavailable';
}
