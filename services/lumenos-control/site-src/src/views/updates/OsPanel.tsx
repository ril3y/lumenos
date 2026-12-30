// "Operating system": A/B system updates over Wi-Fi. Root decides whether this boot may take one;
// on any other install layout the panel says so plainly and offers nothing.
import { Fact } from '../../components/Fact';
import { checkedAt, OS_REASONS, OS_RUNNING_STATES, OS_STATE_LABELS } from './messages';
import type { OsUpdateStatus, UpdateOp } from './types';
import { UpdateDetails } from './UpdateDetails';
import { offeredVersion, unadmittedHeadline } from './presentation';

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
  const installed = os.installed ?? os.version;
  const ahead = Boolean(installed && os.available && installed !== os.available && !os.has_update);
  if (!os.admitted) {
    const headline = unadmittedHeadline(state, os.reason);
    return (
      <article className="upd-panel" data-component="os" aria-label="Operating system">
        <h2>Operating system</h2>
        <p
          className="upd-state"
          data-tone={
            os.reason === 'update_policy_failed' || headline === 'failed'
              ? 'error'
              : headline === 'restart-needed'
                ? 'warn'
                : 'quiet'
          }
        >
          {headline === 'restart-needed'
            ? OS_STATE_LABELS['restart-needed']
            : os.reason === 'update_policy_failed'
              ? state === 'rolled-back'
                ? OS_STATE_LABELS['rolled-back']
                : 'Updates paused'
              : headline === 'failed'
                ? OS_STATE_LABELS.failed
                : headline === 'confirming'
                  ? 'Confirming this system boot…'
                  : OS_STATE_LABELS.unavailable}
        </p>
        <dl className="facts">
          <Fact label="Installed" value={os.version} />
          <Fact label="Install layout" value={layoutText(os)} />
        </dl>
        {os.reason === 'update_policy_failed' ? (
          <p className="upd-banner" data-tone="error" role="status">
            {OS_REASONS.update_policy_failed}
          </p>
        ) : headline === 'restart-needed' || headline === 'failed' ? null : (
          <p className="hint">
            {OS_REASONS[os.reason ?? ''] ?? 'System updates are not offered on this boot.'}
          </p>
        )}
        {os.progress ? (
          <UpdateDetails progress={os.progress} offered={false} fallback={null} system />
        ) : null}
      </article>
    );
  }
  return (
    <article className="upd-panel" data-component="os" aria-label="Operating system">
      <h2>Operating system</h2>
      <p className="upd-state">
        {state === 'up-to-date' && ahead
          ? 'A newer build is installed'
          : OS_STATE_LABELS[state] || 'Check the update status'}
      </p>
      <dl className="facts">
        <Fact label="Installed" value={os.installed ?? os.version} />
        <Fact
          label="Available"
          value={offeredVersion(installed, os.available, os.has_update, os.progress?.known_bad)}
        />
      </dl>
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
        Installing restarts the Mirror. This page reconnects when it is back; sign in again if
        prompted.
      </p>
      <details className="upd-details">
        <summary>Details</summary>
        <dl className="facts">
          <Fact label="Last checked" value={checkedAt(os.last_check)} />
          <Fact label="Install layout" value={layoutText(os)} />
          <Fact
            label="Hardware qualification"
            value={os.hardware_qualified ? 'Recorded' : 'Not recorded'}
          />
        </dl>
        {os.channel ? <p className="upd-channel">Default stable channel: {os.channel}</p> : null}
        <p className="hint">
          Signed system files are verified in the inactive slot. A healthy trial is kept; an
          unhealthy trial falls back to the current system.
        </p>
      </details>
      {!os.hardware_qualified ? (
        <p className="hint upd-qualification" data-testid="os-qualification">
          Hardware qualification is not recorded: this software has no reviewed confirmation of
          trial-boot writes and automatic rollback on hardware. Install only if you can recover the
          Mirror with lemonshatter.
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
