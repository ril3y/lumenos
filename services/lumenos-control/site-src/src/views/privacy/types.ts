// GET /owner/privacy and the confirmed state some POST /owner/privacy/* replies carry.
// Service state is not a hardware mute claim: it covers registered services and fixed brokers.

export type Sensor = 'camera' | 'microphone';

export const SENSORS: readonly Sensor[] = ['camera', 'microphone'];

/** A registered consumer service of one sensor. */
export interface PrivacyService {
  /** Registry id, e.g. "presence-cam". */
  id?: string;
  name: string;
  /** systemd ActiveState, e.g. "active" / "inactive". */
  active: string;
  available: boolean;
  /** Sensors whose blocked access currently refuses this service. */
  privacy_blocked?: string[];
}

/** A fixed broker unit (e.g. camhub.service) that holds the sensor for consumers. */
export interface PrivacyBroker {
  unit: string;
  active: string;
  available: boolean;
}

export interface MicrophoneMeter {
  available?: boolean;
  reason?: string;
}

export interface MicrophoneGain {
  available?: boolean;
  percent?: number;
}

export interface SensorState {
  allowed: boolean;
  in_use_now: boolean;
  activity_unknown?: boolean;
  hardware_verified?: boolean;
  services?: PrivacyService[];
  brokers?: PrivacyBroker[];
  /** Microphone only. */
  meter?: MicrophoneMeter;
  /** Microphone only. */
  gain?: MicrophoneGain;
}

export type PrivacyState = Record<Sensor, SensorState>;

/** True when a reply carries a full privacy state (both sensors). */
export function isPrivacyState(value: unknown): value is PrivacyState {
  const v = value as Partial<PrivacyState> | null;
  return (
    !!v &&
    typeof v === 'object' &&
    SENSORS.every(
      (sensor) =>
        !!v[sensor] &&
        typeof v[sensor].allowed === 'boolean' &&
        typeof v[sensor].in_use_now === 'boolean',
    )
  );
}
