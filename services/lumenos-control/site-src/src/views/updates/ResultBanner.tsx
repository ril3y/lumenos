// The outcome of the last run, from root's boot-bound status: kept, rolled back, failed or stale.
// Nothing here assumes success; an unreadable or stale document says so.
import { checkedAt, PHASE_LABELS } from './messages';
import { restartNeeded } from './presentation';
import type { UpdateProgress } from './types';

interface Props {
  progress: UpdateProgress;
  /** OS wording: a trial boot, health check and fallback slot. */
  system: boolean;
}

function at(progress: UpdateProgress): string {
  return progress.updated_at ? ' (' + checkedAt(progress.updated_at) + ')' : '';
}

export function ResultBanner({ progress, system }: Props) {
  const reason = progress.last_error || 'No reason was recorded.';
  if (system && restartNeeded(progress)) {
    // Before every other branch: an armed trial waits for a restart nobody is making.
    return (
      <p className="upd-banner" data-tone="warn" role="status">
        {'The Mirror could not restart by itself' + at(progress) + ': ' + reason}
      </p>
    );
  }
  if (progress.stale) {
    const step = (PHASE_LABELS[progress.phase] ?? progress.phase).toLowerCase();
    const text =
      system && !progress.this_boot
        ? 'The Mirror restarted, but the update result was never confirmed (last step: ' +
          step +
          ')' +
          at(progress) +
          '. Check again to continue.'
        : 'The last step (' + step + ') stopped before finishing' + at(progress) + '. Check again.';
    return (
      <p className="upd-banner" data-tone="warn" role="status">
        {text}
      </p>
    );
  }
  if (progress.phase === 'committed' && progress.this_boot) {
    return (
      <p className="upd-banner" data-tone="ok" role="status">
        {(progress.current ? 'Installed ' + progress.current + '. ' : 'Installed. ') +
          (system
            ? 'The new system passed its health check and is kept.'
            : 'The display passed its health check.')}
      </p>
    );
  }
  if (progress.phase === 'rolled_back') {
    return (
      <p className="upd-banner" data-tone="error" role="status">
        {'Rolled back' +
          at(progress) +
          ': ' +
          reason +
          (progress.current && !progress.last_error
            ? ' Still running ' + progress.current + '.'
            : '')}
      </p>
    );
  }
  if (progress.phase === 'failed') {
    return (
      <p className="upd-banner" data-tone="error" role="status">
        {(progress.result === 'interrupted' ? 'Interrupted' : 'Failed') +
          at(progress) +
          ': ' +
          reason}
      </p>
    );
  }
  if (system && progress.phase === 'rebooting' && progress.result === 'unhealthy') {
    return (
      <p className="upd-banner" data-tone="warn" role="status">
        {'The new system was not healthy: ' +
          reason +
          ' The Mirror restarts and falls back to the current system if it stays unhealthy.'}
      </p>
    );
  }
  if (system && progress.phase === 'trial') {
    return (
      <p className="upd-banner" data-tone="info" role="status">
        Trying the new system. It is kept once the display, network and SSH are healthy; otherwise
        the Mirror returns to the current system on its own.
      </p>
    );
  }
  return null;
}
