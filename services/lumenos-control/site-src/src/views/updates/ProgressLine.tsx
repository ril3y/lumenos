// The running step in plain words, with a byte bar while downloading or verifying.
import { formatBytes, PHASE_LABELS } from './messages';
import type { UpdateProgress } from './types';

export function ProgressLine({ progress }: { progress: UpdateProgress }) {
  const steps = {
    preparing: 'Preparing',
    downloading: 'Downloading',
    reusing: 'Reusing local data',
    verifying: 'Verifying',
    fallback: 'Downloading full image',
  };
  const label = progress.transfer_phase
    ? steps[progress.transfer_phase]
    : (PHASE_LABELS[progress.phase] ?? progress.phase);
  const { bytes_done: done, bytes_total: total } = progress;
  const measured = typeof done === 'number' && typeof total === 'number' && total > 0;
  return (
    <div className="upd-progress" data-phase={progress.phase}>
      <p className="upd-progress-label">
        <span>{label + '…'}</span>
        {measured ? (
          <span className="upd-progress-bytes">
            {formatBytes(done) + ' of ' + formatBytes(total)}
          </span>
        ) : null}
      </p>
      {measured ? (
        <progress max={total} value={done} aria-label={label} />
      ) : (
        <progress aria-label={label} />
      )}
      {typeof progress.reused_bytes === 'number' && progress.reused_bytes > 0 ? (
        <p className="hint">
          {formatBytes(progress.downloaded_bytes ?? done ?? 0) +
            ' downloaded, ' +
            formatBytes(progress.reused_bytes) +
            ' reused locally'}
        </p>
      ) : null}
      {progress.fallback_reason ? (
        <p className="hint">Full download: {progress.fallback_reason}</p>
      ) : null}
      {progress.file ? <p className="hint">{progress.file}</p> : null}
    </div>
  );
}
