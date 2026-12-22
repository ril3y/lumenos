// "Operating system": OS updates are not qualified yet, so only the layout is reported.
import type { OsUpdateStatus } from './types';

export function OsPanel({ os }: { os: OsUpdateStatus }) {
  const layout = os.slot ? 'Slot ' + os.slot.toUpperCase() : 'Single-root or unknown layout';
  return (
    <article className="upd-panel">
      <h2>Operating system</h2>
      <p className="upd-warning">OS updates are not qualified on hardware yet.</p>
      <p className="hint">{layout + ' · ' + (os.version || 'Version not reported')}</p>
      <button type="button" className="secondary" disabled>
        OS update unavailable
      </button>
    </article>
  );
}
