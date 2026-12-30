// Display (the Mirror page for now): text size, temperature units and the requested idle timeout, with a live sample.
import type { FormEvent } from 'react';
import { ViewSection } from '../../shell/ViewSection';
import { DisplayPreview } from './DisplayPreview';
import { TEXT_SIZES } from './textSizes';
import { useDisplaySettings } from './useDisplaySettings';
import { SetupCardSetting } from './SetupCardSetting';
import { BacklightStatus } from './BacklightStatus';
import { EditLayoutTile } from '../mirror/EditLayoutTile';

export function DisplayView() {
  const { fields, change, save, busy } = useDisplaySettings();

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void save();
  };

  return (
    <ViewSection aria-labelledby="h-display">
      <header className="view-head">
        <h2 id="h-display" className="view-name">
          Display
        </h2>
        <p className="lede">How the Mirror draws its face and your agents&apos; cards.</p>
      </header>
      <form id="settings" className="stack" onSubmit={onSubmit}>
        <div className="pair">
          <div className="field">
            <label htmlFor="textScale">Text size</label>
            <select
              id="textScale"
              name="scale"
              value={fields.scale}
              onChange={(event) => change('scale', event.target.value)}
            >
              {TEXT_SIZES.map((size) => (
                <option key={size.value} value={size.value}>
                  {size.label}
                </option>
              ))}
            </select>
          </div>
          <label className="field">
            Temperature units
            <select
              name="units"
              value={fields.units}
              onChange={(event) => change('units', event.target.value)}
            >
              <option value="F">Fahrenheit (°F)</option>
              <option value="C">Celsius (°C)</option>
            </select>
          </label>
        </div>
        <DisplayPreview scale={fields.scale} units={fields.units} />
        <label className="field">
          Screen off after no motion
          <span className="suffix">
            <input
              name="sleep"
              type="number"
              min="10"
              max="3600"
              required
              value={fields.sleep}
              onChange={(event) => change('sleep', event.target.value)}
            />
            <span>seconds</span>
          </span>
          <small className="hint">
            Requires Backlight dimmer and a reporting Motion &amp; presence service. Sleep time is
            configured separately in Schedules.
          </small>
        </label>
        <BacklightStatus />
        <div className="actions">
          <button className="primary" disabled={busy}>
            Save settings
          </button>
        </div>
      </form>
      <SetupCardSetting />
      <EditLayoutTile />
    </ViewSection>
  );
}
