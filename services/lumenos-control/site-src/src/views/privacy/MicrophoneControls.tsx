// Microphone-only controls: the 5-second input test and the input gain.
import { GainControl } from './GainControl';
import type { PrivacyChange } from './usePrivacy';
import type { SensorState } from './types';

interface Props {
  row: SensorState;
  locked: boolean;
  onChange: (path: string, body: PrivacyChange) => void;
}

function testHint(row: SensorState, meterAvailable: boolean): string {
  if (!meterAvailable) {
    return (
      'Microphone test unavailable: the protected on-screen recording indicator is not ready ' +
      'on this build. Audio will not be recorded for this test.'
    );
  }
  if (!row.allowed) return 'Allow microphone access to test the input.';
  return 'The test shows input level only; audio stays on the Mirror and is not stored.';
}

export function MicrophoneControls({ row, locked, onChange }: Props) {
  const meterAvailable = !!row.meter?.available;
  const gain = row.gain ?? {};
  return (
    <>
      <h4 className="privacy-sub">test and input gain</h4>
      <button
        type="button"
        className="secondary privacy-test"
        disabled={locked || !row.allowed || !meterAvailable}
        onClick={() => onChange('/owner/privacy/microphone/test', {})}
      >
        Test microphone for 5 seconds
      </button>
      <p className="hint">{testHint(row, meterAvailable)}</p>
      {gain.available ? (
        <GainControl
          percent={gain.percent}
          locked={locked}
          allowed={row.allowed}
          onSave={(percent) => onChange('/owner/privacy/microphone/gain', { percent })}
        />
      ) : (
        <p className="hint">Input gain is not exposed by the current audio configuration.</p>
      )}
    </>
  );
}
