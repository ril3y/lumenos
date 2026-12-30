// Updates paused (a file that keeps updates safe failed its check): one message the owner can act
// on, then the Mirror's own report in a quiet line. The step it stopped at is not shown as
// progress, because nothing is moving. It sits in the tile; on a phone, where the two parts share
// a row, the same note is shown full width under them instead (styles/updates.css picks one).
import { OS_REASONS } from './messages';
import type { OsUpdateStatus } from './types';

export function PausedNote({ os, place }: { os: OsUpdateStatus; place: 'tile' | 'below' }) {
  const report = os.progress?.last_error;
  return (
    <div className="upd-paused" data-place={place}>
      <p className="upd-banner" data-tone="error" role="status">
        {OS_REASONS.update_policy_failed}
      </p>
      {report ? (
        <p className="upd-meta upd-paused-report">{'The Mirror reported: ' + report}</p>
      ) : null}
    </div>
  );
}
