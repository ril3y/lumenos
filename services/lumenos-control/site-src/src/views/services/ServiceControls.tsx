// Start mode (Off / Manual / Automatic) and the Start/Stop button.
import { Segmented, type SegmentedOption } from '../../components/Segmented';
import { MODES } from './messages';
import type { ChangeFn, ServiceMode, ServiceRow } from './types';

interface Props {
  row: ServiceRow;
  /** Installed, not privacy-blocked and configured: it may be turned on. */
  usable: boolean;
  locked: boolean;
  onChange: ChangeFn;
}

const STOPPABLE = ['active', 'activating', 'deactivating'];

export function ServiceControls({ row, usable, locked, onChange }: Props) {
  // Set to start at boot but switched off here: no mode is truly selected, and Off reconciles it.
  const half = row.inconsistent;
  const options: SegmentedOption<ServiceMode>[] = MODES.map((mode) => ({
    ...mode,
    disabled: locked || !row.available || (mode.value !== 'off' && !usable),
  }));
  const selectMode = (value: ServiceMode) => {
    if (half || row.mode !== value) {
      onChange(row, { mode: value }, value === 'off' ? 'Turn off' : 'Turn on');
    }
  };

  const stop = STOPPABLE.includes(row.active);
  const powerDisabled = locked || !row.available || (!stop && (!usable || row.mode === 'off'));
  return (
    <div className="svc-controls">
      <Segmented
        label={'Start mode for ' + row.name}
        options={options}
        selected={half ? null : row.mode}
        onSelect={selectMode}
        className="svc-modes"
        optionClassName="svc-mode"
      />
      <button
        type="button"
        className="secondary svc-power"
        disabled={powerDisabled}
        hidden={!stop && row.mode === 'off'}
        onClick={() => onChange(row, { action: stop ? 'stop' : 'start' }, stop ? 'Stop' : 'Start')}
      >
        {stop ? 'Stop' : 'Start'}
      </button>
    </div>
  );
}
