// One sensor's card: access state, current use, consumers and the Allow / Block actions.
import { ConsumerList } from './ConsumerList';
import { MicrophoneControls } from './MicrophoneControls';
import { SENSOR_TITLES } from './messages';
import type { PrivacyChange } from './usePrivacy';
import type { Sensor, SensorState } from './types';

interface Props {
  sensor: Sensor;
  row: SensorState;
  /** Every control is disabled while a request runs or after a failed read. */
  locked: boolean;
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

export function SensorCard({ sensor, row, locked, onChange }: Props) {
  const path = '/owner/privacy/' + sensor;
  const blockedRunning = !row.allowed && row.in_use_now;
  const unknown = !!row.activity_unknown;
  // The primary button is the one the owner most likely needs next.
  const allowPrimary = !row.allowed && !blockedRunning && !unknown;
  const blockPrimary = row.allowed || blockedRunning || unknown;
  const blockLabel =
    !row.allowed && (row.in_use_now || unknown) ? 'Stop ' + sensor + ' users' : 'Block ' + sensor;
  const blockDisabled = !row.allowed && !row.in_use_now && !unknown;

  return (
    <article
      className={blockedRunning ? 'privacy-card privacy-warning' : 'privacy-card'}
      data-sensor={sensor}
    >
      <h2>{SENSOR_TITLES[sensor]}</h2>
      <p className="privacy-state">
        {row.allowed
          ? 'Access allowed — registered services can be enabled.'
          : 'Access blocked — new registered service starts are refused.'}
      </p>
      <p className="privacy-usage">{usageText(sensor, row, blockedRunning)}</p>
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
      <ConsumerList sensor={sensor} row={row} />
      <div className="actions">
        <button
          type="button"
          className={allowPrimary ? 'primary' : 'secondary'}
          disabled={locked || row.allowed}
          onClick={() => onChange(path, { allowed: true })}
        >
          {'Allow ' + sensor}
        </button>
        <button
          type="button"
          className={blockPrimary ? 'primary' : 'secondary'}
          disabled={locked || blockDisabled}
          onClick={() => onChange(path, { allowed: false })}
        >
          {blockLabel}
        </button>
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
