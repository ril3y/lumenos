// The simulator row above the artboard: text size, sample data, awake/asleep, presence, agent
// overlays and cycle playback. None of it is saved.
import { SIZES } from './editor/messages';
import type { Scenario } from './editor/model';
import type { Overlay, Presence } from './editor/types';
import { useFaceEditor } from './editor/useFaceEditor';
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
  const editor = useFaceEditor();
  return (
    <div className="fe-sim" role="group" aria-label="Simulated face">
      <SimControl
        id="fe-scale"
        label="Text size"
        value={editor.scale}
        options={SIZES}
        onPick={(v) => editor.setScale(Number(v))}
      />
      <button type="button" className="fe-toggle" onClick={editor.checkAll}>
        Check all four
      </button>
      <SimControl
        id="fe-scenario"
        label="Sample"
        value={editor.scenario}
        options={SCENARIOS}
        onPick={(v) => editor.setScenario(v as Scenario)}
      />
      <SimControl
        id="fe-awake"
        label="Mirror"
        value={editor.awake ? 'awake' : 'asleep'}
        options={AWAKE}
        onPick={(v) => editor.setAwake(v === 'awake')}
      />
      <SimControl
        id="fe-presence"
        label="Presence"
        value={editor.sig}
        options={PRESENCE}
        onPick={(v) => editor.setPresence(v as Presence)}
      />
      <SimControl
        id="fe-overlay"
        label="Agents"
        value={editor.overlay}
        options={OVERLAYS}
        onPick={(v) => editor.setOverlay(v as Overlay)}
      />
      <button
        type="button"
        className="fe-toggle"
        aria-pressed={String(editor.play) as 'true' | 'false'}
        onClick={editor.togglePlay}
      >
        {editor.play ? 'Pause cycles' : 'Play cycles'}
      </button>
    </div>
  );
}
