// The simulator row above the artboard: text size, sample data, awake/asleep, presence, agent
// overlays and cycle playback. None of it is saved.
import { SIZES } from './editor/messages';
import type { Scenario } from './editor/model';
import type { Overlay, Presence } from './editor/types';
import { useEditorActions, useSimulator } from './editor/useFaceEditor';
import { SimControl } from './SimControl';

const SCENARIOS = [
  ['typical', 'Typical'],
  ['longest', 'Longest strings'],
  ['none', 'No data'],
] as const;
const AWAKE = [
  ['awake', 'Awake'],
  ['asleep', 'Asleep'],
] as const;
const PRESENCE = [
  ['present', 'Present'],
  ['absent', 'Absent'],
  ['unknown', 'Unknown'],
] as const;
const OVERLAYS = [
  ['none', 'None'],
  ['toasts', '3 notifications'],
  ['main', 'Main card'],
  ['stage', 'Full screen (Stage)'],
] as const;

export function SimControls() {
  const simulator = useSimulator();
  const { showChecks } = useEditorActions();
  return (
    <div className="fe-sim" role="group" aria-label="Simulated face">
      <SimControl
        id="fe-scale"
        label="Text size"
        value={simulator.scale}
        options={SIZES}
        onPick={(value) => simulator.setScale(Number(value))}
      />
      <button type="button" className="fe-toggle" onClick={showChecks}>
        Check all four
      </button>
      <SimControl
        id="fe-scenario"
        label="Sample"
        value={simulator.scenario}
        options={SCENARIOS}
        onPick={(value) => simulator.setScenario(value as Scenario)}
      />
      <SimControl
        id="fe-awake"
        label="Mirror"
        value={simulator.awake ? 'awake' : 'asleep'}
        options={AWAKE}
        onPick={(value) => simulator.setAwake(value === 'awake')}
      />
      <SimControl
        id="fe-presence"
        label="Presence"
        value={simulator.presence}
        options={PRESENCE}
        onPick={(value) => simulator.setPresence(value as Presence)}
      />
      <SimControl
        id="fe-overlay"
        label="Agents"
        value={simulator.overlay}
        options={OVERLAYS}
        onPick={(value) => simulator.setOverlay(value as Overlay)}
      />
      <button
        type="button"
        className="fe-toggle"
        aria-pressed={simulator.play ? 'true' : 'false'}
        onClick={simulator.togglePlay}
      >
        {simulator.play ? 'Pause cycles' : 'Play cycles'}
      </button>
    </div>
  );
}
