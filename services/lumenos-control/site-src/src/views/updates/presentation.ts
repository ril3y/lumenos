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

// 'busy' only means another update holds the shared lock: that part is waiting, not working.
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

export type AttentionNote = 'working' | 'needs attention' | 'update';

/** What one part needs from the owner, so Home can say it without opening Updates. */
export function attentionNote(
  state: string | undefined,
  hasUpdate: boolean | undefined,
): AttentionNote | undefined {
  if (WORKING.includes(state ?? '')) return 'working';
  if (ATTENTION.includes(state ?? '')) return 'needs attention';
  if (hasUpdate || state === 'available') return 'update';
  return undefined;
}

const MOVING: readonly string[] = [
  'checking',
  'downloading',
  'verifying',
  'staged',
  'rebooting',
  'trial',
];

/** The updater document shows a step still in progress (not a stale one nobody is running). */
export function isMoving(progress: { phase: string; stale: boolean } | null | undefined): boolean {
  return Boolean(progress && !progress.stale && MOVING.includes(progress.phase));
}

export function layoutText(layout: string | undefined, slot: string | null): string {
  if (layout === 'ab-1') return 'A/B' + (slot ? ' · running slot ' + slot.toUpperCase() : '');
  if (layout === 'single-root') return 'Single system';
  return 'Unknown';
}

interface PartSummary {
  state?: string;
  has_update?: boolean;
  available?: string | null;
  last_check?: number | null;
  progress?: { known_bad: boolean } | null;
}

const NOTE_RANK: Readonly<Record<AttentionNote, number>> = {
  working: 3,
  'needs attention': 2,
  update: 1,
};

/** Home's one line about updates: "Up to date", "0.7.2 available", "Updating…" and so on. */
export function updatesSummary(
  ui: PartSummary,
  os: PartSummary,
): { text: string; note: AttentionNote | undefined } {
  const offered = (part: PartSummary) => Boolean(part.has_update && !part.progress?.known_bad);
  const notes = [ui, os]
    .map((part) => attentionNote(part.state, offered(part)))
    .filter((note): note is AttentionNote => note !== undefined)
    .sort((a, b) => NOTE_RANK[b] - NOTE_RANK[a]);
  const note = notes[0];
  if (note === 'working') return { text: 'Updating…', note };
  if (note === 'needs attention') return { text: 'Needs attention', note };
  const offers = [ui, os]
    .filter((part) => offered(part) && part.available)
    .map((part) => part.available as string);
  if (offers.length === 1) return { text: offers[0] + ' available', note: 'update' };
  if (offers.length > 1) return { text: offers.length + ' updates available', note: 'update' };
  if (note === 'update') return { text: 'Update available', note };
  if ([ui, os].some((part) => part.progress?.known_bad))
    return { text: 'Waiting for a newer release', note: undefined };
  const unchecked = [ui, os].some((part) => part.state === 'not-checked' && !part.last_check);
  return { text: unchecked ? 'Not checked yet' : 'Up to date', note: undefined };
}
