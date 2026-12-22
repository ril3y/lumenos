// The registered consumers and available brokers of one sensor, with their unit state.
import { SENSOR_TITLES } from './messages';
import type { Sensor, SensorState } from './types';

interface Props {
  sensor: Sensor;
  row: SensorState;
}

export function ConsumerList({ sensor, row }: Props) {
  const title = SENSOR_TITLES[sensor];
  const brokers = (row.brokers ?? []).filter((broker) => broker.available);
  return (
    <ul className="privacy-consumers">
      {(row.services ?? []).map((service, index) => (
        <li key={'s' + index}>
          {service.name +
            ' · ' +
            (service.available ? service.active : 'not installed') +
            (service.privacy_blocked?.length ? ' · blocked by ' + title + ' off' : '')}
        </li>
      ))}
      {brokers.map((broker, index) => (
        <li key={'b' + index}>
          {(broker.unit === 'camhub.service' ? 'Camera hub' : broker.unit) + ' · ' + broker.active}
        </li>
      ))}
    </ul>
  );
}
