// "Operating system": A/B system updates over Wi-Fi. Root decides whether this boot may take one;
// on any other install layout the panel says so plainly and offers nothing.
import { Fact } from '../../components/Fact';
import { checkedAt, OS_REASONS, OS_RUNNING_STATES, OS_STATE_LABELS } from './messages';
import type { OsUpdateStatus, UpdateOp } from './types';
import { UpdateDetails } from './UpdateDetails';

interface Props {
  os: OsUpdateStatus;
  locked: boolean;
  onRequest: (op: UpdateOp) => void;
}

function layoutText(os: OsUpdateStatus): string {
  if (os.layout === 'ab-1')
    return 'A/B' + (os.slot ? ' · running slot ' + os.slot.toUpperCase() : '');
  if (os.layout === 'single-root') return 'Single system';
  return 'Unknown';
}

export function OsPanel({ os, locked, onRequest }: Props) {
  const state = os.state ?? 'unavailable';
  const running = OS_RUNNING_STATES.includes(state);
  if (!os.admitted) {
    return (
      <article className="upd-panel" data-component="os" aria-label="Operating system">
        <h2>Operating system</h2>
        <p className="upd-state" data-tone="quiet">
          {OS_STATE_LABELS.unavailable}
        </p>
        <dl className="facts">
          <Fact label="Installed" value={os.version} />
          <Fact label="Install layout" value={layoutText(os)} />
        </dl>
        <p className="hint">
          {OS_REASONS[os.reason ?? ''] ?? 'System updates are not offered on this boot.'}
        </p>
        {os.progress ? (
          <UpdateDetails progress={os.progress} offered={false} fallback={null} system />
        ) : null}
      </article>
    );
  }
  return (
    <article className="upd-panel" data-component="os" aria-label="Operating system">
      <h2>Operating system</h2>
      <p className="upd-state">{OS_STATE_LABELS[state] || 'Check the update status'}</p>
      <dl className="facts">
        <Fact label="Installed" value={os.installed ?? os.version} />
        <Fact
          label="Available"
          value={
            os.has_update && os.progress?.known_bad
              ? os.available + ' (failed earlier; not offered)'
              : os.has_update
                ? os.available
                : os.available
                  ? 'Up to date'
                  : null
          }
        />
        <Fact label="Last checked" value={checkedAt(os.last_check)} />
        <Fact label="Install layout" value={layoutText(os)} />
        <Fact
          label="Hardware qualification"
          value={os.hardware_qualified ? 'Passed' : 'Not yet qualified'}
        />
      </dl>
      {os.channel ? <p className="upd-channel">{os.channel}</p> : null}
      <UpdateDetails
        progress={os.progress}
        offered={Boolean(os.has_update && !os.progress?.known_bad)}
        fallback={null}
        system
      />
      {os.progress_withheld ? (
        <p className="hint">
          {running
            ? 'Waiting for the system updater’s first report on this request.'
            : 'The system updater left no report for this request. Check again to see where things stand.'}
        </p>
      ) : null}
      {state === 'status-unavailable' ? (
        <p className="upd-banner" data-tone="warn" role="status">
          The system updater’s status could not be read. Nothing is assumed; refresh to try again.
        </p>
      ) : null}
      <p className="hint">
        Only signed system releases are installed. Install now downloads the new system next to the
        current one and verifies every byte, then restarts the Mirror to try it. If the new system
        is not healthy, the Mirror rolls back to the current one automatically.
      </p>
      {!os.hardware_qualified ? (
        <p className="hint upd-qualification" data-testid="os-qualification">
          This boot confirmed the A/B layout: the running slot is active and no trial is pending.
          That is not hardware qualification. The trial-boot writes and automatic rollback have not
          yet passed hardware tests on this Mirror, so install only if you can recover it with
          lemonshatter.
        </p>
      ) : null}
      <div className="actions">
        <button
          type="button"
          className={os.can_install ? 'secondary' : 'primary'}
          disabled={locked || !os.can_check}
          onClick={() => onRequest('os-check')}
        >
          Check now
        </button>
        <button
          type="button"
          className="primary"
          disabled={locked || !os.can_install}
          onClick={() => onRequest('os-install')}
        >
          Install and restart
        </button>
      </div>
      {!os.can_install ? (
        <p className="hint">
          {running
            ? 'Install stays disabled while an update runs.'
            : 'Install stays disabled until a newer eligible release is checked.'}
        </p>
      ) : null}
    </article>
  );
}
