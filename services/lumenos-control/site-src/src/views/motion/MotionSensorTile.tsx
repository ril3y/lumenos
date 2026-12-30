// The motion sensor tile: whether the sensor the rule depends on is reporting, and that turning
// it on is a separate step from saving the face.
import { Tile } from '../../components/Tile';
import { MotionSensorStatus } from './MotionSensorStatus';

export function MotionSensorTile() {
  return (
    <Tile title="motion sensor" titleId="tile-motion-sensor" className="sched-tile">
      <div className="sched-body tile-scroll">
        <MotionSensorStatus />
        <p className="fe-help">
          Turning the sensor on is a separate step; saving the face never does. Mirrors on older
          display software show the scheduled page only.
        </p>
      </div>
    </Tile>
  );
}
