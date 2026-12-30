// Camera & microphone: owner-only sensor permissions. Service state is not a hardware mute
// claim; the tiles say what is and is not verified. One screen on laptops: a status bar, then one
// tile per sensor (the microphone's test and gain sit beside its access on wide screens).
import { ViewSection } from '../../shell/ViewSection';
import { SensorCard } from './SensorCard';
import { SENSORS } from './types';
import { usePrivacy } from './usePrivacy';

export function PrivacyView() {
  const {
    value,
    confirmed,
    generation,
    listLocked,
    refreshLocked,
    ariaBusy,
    result,
    checked,
    read,
    change,
  } = usePrivacy();
  return (
    <ViewSection
      aria-label="Camera & microphone"
      aria-busy={ariaBusy || undefined}
      className="fit privacy"
    >
      <h2 className="view-name">Camera & microphone</h2>
      <div className="privacy-bar">
        <p className="privacy-lede">
          Choose whether registered services may use these sensors. Access is blocked until you
          allow it.
        </p>
        <div className="privacy-bar-side">
          <p className="privacy-checked">{checked}</p>
          <button
            type="button"
            className="secondary"
            disabled={refreshLocked}
            onClick={() => void read()}
          >
            Refresh privacy status
          </button>
        </div>
        <p className="privacy-note">
          Allowing access does not start anything. Choose Automatic or Manual in Services to use it.
          Blocking access asks all listed services to stop and prevents them from starting.
        </p>
        <p className="privacy-result" role="status" data-tone={result.tone}>
          {result.text}
        </p>
      </div>
      <div className="privacy-list">
        {value ? (
          SENSORS.map((sensor) => (
            <SensorCard
              key={sensor + generation}
              sensor={sensor}
              row={value[sensor]}
              confirmed={confirmed}
              locked={listLocked}
              onChange={(path, body) => void change(path, body)}
            />
          ))
        ) : (
          <p role="status" className="privacy-wait">
            Checking camera and microphone…
          </p>
        )}
      </div>
    </ViewSection>
  );
}
