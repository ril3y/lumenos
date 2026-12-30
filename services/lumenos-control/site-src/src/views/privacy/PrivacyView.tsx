// Camera & microphone: owner-only sensor permissions. Service state is not a hardware mute
// claim; the cards say what is and is not verified.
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
    <ViewSection aria-label="Camera & microphone" aria-busy={ariaBusy || undefined}>
      <header className="view-head">
        <h2 className="view-name">Camera & microphone</h2>
        <p className="lede">
          Choose whether registered services may use these sensors. Access is blocked until you
          allow it.
        </p>
        <button
          type="button"
          className="secondary"
          disabled={refreshLocked}
          onClick={() => void read()}
        >
          Refresh privacy status
        </button>
      </header>
      <p className="privacy-result" role="status" data-tone={result.tone}>
        {result.text}
      </p>
      <p className="privacy-checked">{checked}</p>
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
          <p role="status">Checking camera and microphone…</p>
        )}
      </div>
    </ViewSection>
  );
}
