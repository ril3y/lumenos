// The live status line in plain words ("Awake · Showing Home · Someone in front"), or plainly what
// is not known, with the camera indicator and the way to Look in beside it.
import type { Presence } from '../face/editor/types';
import { LookInLink } from '../camera/LookInLink';
import { CameraLine } from './CameraLine';
import { PRESENCE_WORDS, type LiveReading } from './liveState';
import type { Evidence } from './useMirrorLive';
import type { SensorState } from '../privacy/types';

interface Props {
  reading: Evidence<LiveReading>;
  camera: Evidence<SensorState>;
  /** The live scene: the page name (null until the face loads), awake and presence. */
  page: string | null;
  awake: boolean;
  presence: Presence;
}

function words({ reading, page, awake, presence }: Props): { live: boolean; parts: string[] } {
  if (reading.failed) return { live: false, parts: ['Can’t reach the Mirror right now'] };
  if (!reading.value) return { live: false, parts: ['Checking the Mirror…'] };
  if (!reading.value.connected) return { live: false, parts: ['Mirror display not reporting'] };
  const parts = [awake ? 'Awake' : 'Asleep'];
  if (awake && page) parts.push('Showing ' + page);
  parts.push(PRESENCE_WORDS[presence]);
  return { live: true, parts };
}

export function StatusLine(props: Props) {
  const { live, parts } = words(props);
  return (
    <div className="mirror-status">
      <p className="mirror-now" id="mirror-now" aria-live="polite" data-live={String(live)}>
        <i aria-hidden="true" />
        {parts.map((part, index) => (
          <span key={part}>
            {index ? (
              <b className="mirror-sep" aria-hidden="true">
                ·
              </b>
            ) : null}
            {part}
          </span>
        ))}
      </p>
      <div className="mirror-cams">
        <CameraLine camera={props.camera} />
        <LookInLink />
      </div>
    </div>
  );
}
