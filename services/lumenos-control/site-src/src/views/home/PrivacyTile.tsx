// Home's camera & microphone tile: whether each sensor is blocked, allowed or in use now. Links to
// Privacy. Service state, not a hardware mute claim (see the Privacy view).
import type { PrivacyState, SensorState } from '../privacy/types';
import { HomeTile } from './HomeTile';

function sensorText(row: SensorState): { text: string; inUse: boolean } {
  if (row.in_use_now) return { text: 'In use now', inUse: true };
  return { text: row.allowed ? 'Allowed' : 'Blocked', inUse: false };
}

export function PrivacyTile({ state }: { state: PrivacyState | null | undefined }) {
  if (!state) {
    return (
      <HomeTile
        href="#privacy"
        title="camera & microphone"
        value={state === null ? 'Status not available' : 'Reading…'}
        tone="quiet"
      />
    );
  }
  const camera = sensorText(state.camera);
  const microphone = sensorText(state.microphone);
  return (
    <HomeTile href="#privacy" title="camera & microphone">
      <span className="home-pairs">
        <span className="home-pair" data-tone={camera.inUse ? 'danger' : undefined}>
          <span>Camera</span>
          <b>{camera.text}</b>
        </span>
        <span className="home-pair" data-tone={microphone.inUse ? 'danger' : undefined}>
          <span>Microphone</span>
          <b>{microphone.text}</b>
        </span>
      </span>
    </HomeTile>
  );
}
