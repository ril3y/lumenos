// The Mirror page's display setting tiles: text size, temperature units and the screen-off timer.
// They edit the Display settings draft (useDisplaySettings); Save settings sends it.
import { Segmented, type SegmentedOption } from '../../components/Segmented';
import { Tile } from '../../components/Tile';
import { TEXT_SIZES } from '../display/textSizes';
import type { DisplayFields } from '../display/useDisplaySettings';
import { screenOffChoices } from './screenOff';

interface Props {
  fields: DisplayFields;
  change: (name: keyof DisplayFields, value: string) => void;
}

const UNITS: readonly SegmentedOption<string>[] = [
  { value: 'F', label: '°F', ariaLabel: 'Fahrenheit' },
  { value: 'C', label: '°C', ariaLabel: 'Celsius' },
];

/** The offered sizes, plus a saved size that is not one of them, so it is never lost. */
function sizeOptions(scale: string): SegmentedOption<string>[] {
  const known = TEXT_SIZES.map((size) => ({ value: size.value, label: size.label }));
  return known.some((size) => size.value === scale)
    ? known
    : [...known, { value: scale, label: scale + '×' }];
}

export function TextSizeTile({ fields, change }: Props) {
  return (
    <Tile title="text size" titleId="tile-text-size" className="mirror-text-size">
      <Segmented
        label="Text size"
        className="seg"
        options={sizeOptions(fields.scale)}
        selected={fields.scale}
        onSelect={(value) => change('scale', value)}
      />
    </Tile>
  );
}

export function TemperatureTile({ fields, change }: Props) {
  return (
    <Tile title="temperature" titleId="tile-temperature" className="mirror-units">
      <Segmented
        label="Temperature units"
        className="seg"
        options={UNITS}
        selected={fields.units}
        onSelect={(value) => change('units', value)}
      />
    </Tile>
  );
}

export function ScreenOffTile({ fields, change }: Props) {
  return (
    <Tile title="screen off" titleId="tile-screen-off" className="mirror-screen-off">
      <p className="hint">after no motion for</p>
      <select
        name="sleep"
        aria-label="Screen off after no motion"
        value={fields.sleep}
        onChange={(event) => change('sleep', event.target.value)}
      >
        {screenOffChoices(fields.sleep).map((choice) => (
          <option key={choice.value} value={choice.value}>
            {choice.label}
          </option>
        ))}
      </select>
    </Tile>
  );
}
