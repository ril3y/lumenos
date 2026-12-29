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
  if (state === 'installing' || state === 'rebooting') return true;
  return (
    !stale && ['downloading', 'verifying', 'staged', 'rebooting', 'trial'].includes(phase ?? '')
  );
}
