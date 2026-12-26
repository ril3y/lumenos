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
    return (
      SENSOR_TITLES[sensor] +
      ' access is blocked, but a ' +
      sensor +
      ' user is still running. Stop ' +
      sensor +
      ' users below.'
    );
  }
  if (row.activity_unknown)
    return 'Consumer activity could not be confirmed. Refresh or retry Off.';
  if (row.in_use_now) return 'In use now by a registered consumer.';
  return 'No registered consumer is active.';
}

export function SensorCard({ sensor, row, locked, confirmed, onChange }: Props) {
  const path = '/owner/privacy/' + sensor;
  const blockedRunning = !row.allowed && row.in_use_now;
  const unknown = !!row.activity_unknown;

  return (
    <article
      className={blockedRunning ? 'privacy-card privacy-warning' : 'privacy-card'}
      data-sensor={sensor}
    >
      <h2>{SENSOR_TITLES[sensor]}</h2>
      <p className="privacy-state">
        {!confirmed
          ? 'Access status not confirmed.'
          : row.allowed
            ? 'Access allowed — registered services can be enabled.'
            : 'Access blocked — new registered service starts are refused.'}
      </p>
      <p className="privacy-usage">
        {confirmed ? usageText(sensor, row, blockedRunning) : 'Current use is not confirmed.'}
      </p>
      <p className="hint">
        This reports registered services and fixed brokers. Other processes and a physical hardware
        mute are not verified.
      </p>
      {sensor === 'camera' ? (
        <p className="hint">
          Camera hardware and LED state have not been verified here. Live camera preview is not
          available.
        </p>
      ) : null}
      {confirmed ? <ConsumerList sensor={sensor} row={row} /> : null}
      <div className="actions">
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
          className="privacy-modes"
          optionClassName="secondary privacy-mode"
        />
        {!row.allowed && (blockedRunning || unknown) ? (
          <button
            type="button"
            className="secondary"
            disabled={locked}
            onClick={() => onChange(path, { allowed: false })}
          >
            {'Stop ' + sensor + ' users'}
          </button>
        ) : null}
      </div>
      <p className="hint">
        Allowing access does not start anything. Choose Automatic or Manual in Services to enable a
        consumer. Blocking access stops and disables every registered consumer.
      </p>
      {sensor === 'microphone' ? (
        <MicrophoneControls row={row} locked={locked} onChange={onChange} />
      ) : null}
      <a href="#services">Manage services</a>
    </article>
  );
}
