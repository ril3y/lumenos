// "Mirror display software": installed/available versions and the Check/Install buttons.
import { Fact } from '../../components/Fact';
import { checkedAt, RUNNING_STATES, STATE_LABELS } from './messages';
import type { UiUpdateStatus, UpdateOp } from './types';

interface Props {
  ui: UiUpdateStatus;
  /** Disable every button (a request is in flight or the last read failed). */
  locked: boolean;
  onRequest: (op: UpdateOp) => void;
}

export function UiPanel({ ui, locked, onRequest }: Props) {
  const running = RUNNING_STATES.includes(ui.state);
  const notDowngraded =
    ui.available && !ui.has_update && ui.installed && ui.available !== ui.installed;
  return (
    <article className="upd-panel">
      <h2>Mirror display software</h2>
      <p className="upd-state">{STATE_LABELS[ui.state] || 'Check the update status'}</p>
      <dl className="facts">
        <Fact label="Installed" value={ui.installed} />
        <Fact label="Signed channel" value={ui.available} />
        <Fact label="Last checked" value={checkedAt(ui.last_check)} />
        <Fact label="Automatic install hours" value={ui.install_hours || 'Any time'} />
      </dl>
      <p className="upd-channel">{ui.channel}</p>
      {notDowngraded ? (
        <p className="hint">
          {'The signed channel has ' +
            ui.available +
            '. This Mirror has ' +
            ui.installed +
            '; it will not be downgraded.'}
        </p>
      ) : null}
      <p className="hint">
        Only signed UI releases are installed. Install now bypasses the time window and restarts the
        display; the page stays available. The updater checks health and attempts rollback on
        failure.
      </p>
      <div className="actions">
        <button
          type="button"
          className={ui.can_install ? 'secondary' : 'primary'}
          disabled={locked || !ui.can_check}
          onClick={() => onRequest('check')}
        >
          Check now
        </button>
        <button
          type="button"
          className="primary"
          disabled={locked || !ui.can_install}
          onClick={() => onRequest('install')}
        >
          {ui.state === 'recovery-required' ? 'Finish recovery' : 'Install now'}
        </button>
      </div>
      {!ui.can_install ? (
        <p className="hint">
          {running
            ? 'Install stays disabled while an updater is running.'
            : 'Install stays disabled until a newer eligible release is checked.'}
        </p>
      ) : null}
    </article>
  );
}
