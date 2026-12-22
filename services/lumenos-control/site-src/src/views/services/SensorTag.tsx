// "Camera" / "Microphone" tag next to a service that uses that sensor.
import { Icon } from '../../components/Icon';
import type { Sensor } from './types';

export function SensorTag({ sensor }: { sensor: Sensor }) {
  return (
    <span className="svc-sensor">
      <Icon name={sensor === 'camera' ? 'camera' : 'mic'} />
      {sensor === 'camera' ? 'Camera' : 'Microphone'}
    </span>
  );
}
