// One sensor's card: access state, current use, consumers and the Allow / Block actions.
import { ConsumerList } from './ConsumerList';
import { MicrophoneControls } from './MicrophoneControls';
import { SENSOR_TITLES } from './messages';
import type { PrivacyChange } from './usePrivacy';
import type { Sensor, SensorState } from './types';
import { Segmented } from '../../components/Segmented';

interface Props {
  sensor: Sensor;
  row: SensorState;
  /** Every control is disabled while a request runs or after a failed read. */
  locked: boolean;
  confirmed: boolean;
  onChange: (path: string, body: PrivacyChange) => void;
}

function usageText(sensor: Sensor, row: SensorState, blockedRunning: boolean): string {
  if (blockedRunning) {
    const names = (row.services ?? []).filter((s) => s.active === 'active').map((s) => s.name);
    return (
      (names.length ? names.join(', ') : SENSOR_TITLES[sensor] + ' software') +
      ' is still running. Use Stop ' +
      sensor +
      ' users above.'
    );
  }
  if (row.activity_unknown) return 'Current use is not confirmed. Refresh to check.';
  if (row.in_use_now) return 'In use now.';
  return 'No ' + sensor + ' service is running.';
}

export function SensorCard({ sensor, row, locked, confirmed, onChange }: Props) {
  const path = '/owner/privacy/' + sensor;
  const blockedRunning = !row.allowed && row.in_use_now;
  const unknown = !!row.activity_unknown;

  return (
    <article
      className={'tile privacy-card' + (blockedRunning ? ' privacy-warning' : '')}
      data-sensor={sensor}
      aria-labelledby={'privacy-' + sensor}
    >
      <div className="privacy-access">
        <h3 id={'privacy-' + sensor} className="tile-title">
          {SENSOR_TITLES[sensor].toLowerCase()}
        </h3>
        <p className="privacy-state">
          {!confirmed
            ? 'Access status not confirmed.'
            : row.allowed
              ? SENSOR_TITLES[sensor] + ' is allowed. Turn on a service when you need it.'
              : SENSOR_TITLES[sensor] + ' is off for Mirror services.'}
        </p>
        <div className="actions privacy-actions">
          <Segmented
            label={SENSOR_TITLES[sensor] + ' access'}
            selected={confirmed ? (row.allowed ? 'allowed' : 'blocked') : null}
            options={[
              {
                value: 'allowed',
                label: 'Allowed',
                ariaLabel: 'Allow ' + sensor,
                disabled: locked || row.allowed,
              },
              {
                value: 'blocked',
                label: 'Blocked',
                ariaLabel: 'Block ' + sensor,
                disabled: locked || !row.allowed,
              },
            ]}
            onSelect={(next) => onChange(path, { allowed: next === 'allowed' })}
            className="seg privacy-modes"
            optionClassName="privacy-mode"
          />
          {!row.allowed && (blockedRunning || unknown) ? (
            <button
              type="button"
              className="danger privacy-stop"
              disabled={locked}
              onClick={() => onChange(path, { allowed: false })}
            >
              {'Stop ' + sensor + ' users'}
            </button>
          ) : null}
        </div>
        <p className="privacy-usage">
          {confirmed ? usageText(sensor, row, blockedRunning) : 'Current use is not confirmed.'}
        </p>
        {confirmed ? <ConsumerList sensor={sensor} row={row} /> : null}
        <p className="hint">
          This covers the Mirror services listed above. Other software and a physical mute switch
          have not been checked.
        </p>
        {sensor === 'camera' ? (
          <p className="hint">
            Camera hardware and LED state have not been verified here. Live camera preview is not
            available.
          </p>
        ) : null}
        <a href="#system" className="privacy-manage">
          Manage services
        </a>
      </div>
      {sensor === 'microphone' ? (
        <div className="privacy-mic">
          <MicrophoneControls row={row} locked={locked} onChange={onChange} />
        </div>
      ) : null}
    </article>
  );
}
