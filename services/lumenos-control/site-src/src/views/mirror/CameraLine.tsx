// The camera indicator on the Mirror page: whether the camera is on, allowed or blocked, from the
// privacy status (registered services and fixed brokers, not a hardware claim). It links to Privacy.
import { Icon } from '../../components/Icon';
import type { SensorState } from '../privacy/types';
import type { Evidence } from './useMirrorLive';

const RUNNING = ['active', 'activating', 'deactivating'];

function describe({ value, failed }: Evidence<SensorState>): {
  state: 'on' | 'off' | 'idle' | 'unknown';
  lead: string;
  rest: string;
} {
  if (!value || failed) {
    return { state: 'unknown', lead: 'Camera status unknown', rest: '' };
  }
  if (!value.allowed) return { state: 'off', lead: 'Camera off', rest: ', blocked in Privacy' };
  if (value.in_use_now) {
    const running = (value.services ?? []).filter((service) => RUNNING.includes(service.active));
    const presenceOnly =
      running.length > 0 && running.every((service) => service.id === 'presence-cam');
    return { state: 'on', lead: 'Camera on', rest: presenceOnly ? ', sensing presence only' : '' };
  }
  if (value.activity_unknown) {
    return { state: 'unknown', lead: 'Camera allowed', rest: ', activity unknown' };
  }
  return { state: 'idle', lead: 'Camera allowed', rest: ', not in use' };
}

export function CameraLine({ camera }: { camera: Evidence<SensorState> }) {
  const { state, lead, rest } = describe(camera);
  return (
    <a className="mirror-cam" id="mirror-cam" href="#privacy" data-state={state}>
      <Icon name="video" />
      <span>
        <strong>{lead}</strong>
        {rest}
      </span>
    </a>
  );
}
