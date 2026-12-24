// The running step in plain words, with a byte bar while downloading or verifying.
import { formatBytes, PHASE_LABELS } from './messages';
import type { UpdateProgress } from './types';

export function ProgressLine({ progress }: { progress: UpdateProgress }) {
  const label = PHASE_LABELS[progress.phase] ?? progress.phase;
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
      {progress.file ? <p className="hint">{progress.file}</p> : null}
    </div>
  );
}
