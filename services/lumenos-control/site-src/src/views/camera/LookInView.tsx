// Look in (#mirror/look): the Mirror's camera, live, for the signed-in owner. The Mirror shows
// its "Camera is being viewed" sign the whole time and stops sending pictures without it; nothing
// is saved. One button starts, stops and starts again, so keyboard focus stays where it is.
import { useEffect } from 'react';
import { Icon } from '../../components/Icon';
import { useView } from '../../hooks/useView';
import { ViewSection } from '../../shell/ViewSection';
import { LookInPicture } from './LookInPicture';
import type { LookInState } from './lookIn';
import {
  endedText,
  IDLE_TEXT,
  LIVE,
  NOT_SAVED,
  SIGN_RULE,
  STARTING,
  timeLeftText,
} from './messages';
import { useLookIn } from './useLookIn';

function sentence(state: LookInState): string {
  switch (state.phase) {
    case 'starting':
      return STARTING;
    case 'live':
      return LIVE;
    case 'ended':
      return endedText(state.reason, state.text, state.max_s);
    default:
      return IDLE_TEXT;
  }
}

const BUTTON = {
  idle: { label: 'Look in', icon: 'camera', tone: 'primary' },
  starting: { label: 'Cancel', icon: 'stop', tone: 'secondary' },
  live: { label: 'Stop', icon: 'stop', tone: 'danger' },
  ended: { label: 'Look in again', icon: 'camera', tone: 'primary' },
} as const;

export function LookInView() {
  const { active } = useView();
  const { capable, state, start, stop, pictureFailed } = useLookIn();
  const { phase } = state;
  const button = BUTTON[phase];
  const waiting = phase === 'starting';
  const refused = phase === 'ended' && state.reason !== 'stopped';

  // A Mirror that cannot do this has no such page: go back to the Mirror page.
  useEffect(() => {
    if (active && !capable) location.replace('#mirror');
  }, [active, capable]);

  if (!capable) return <ViewSection aria-label="Look in" />;

  return (
    <ViewSection aria-labelledby="h-camera" className="lookin" data-phase={phase}>
      <h2 id="h-camera" className="view-name">
        Look in
      </h2>
      <div className="lookin-body">
        <div className="lookin-stage">
          <div className="lookin-frame" aria-busy={waiting}>
            {phase === 'live' ? (
              <>
                <LookInPicture src={state.src} onFail={pictureFailed} />
                <span className="lookin-tag">Live</span>
              </>
            ) : (
              <p className="lookin-off">
                <Icon name="camera" />
                {waiting ? 'Waiting for the Mirror' : 'Not looking in'}
              </p>
            )}
          </div>
        </div>
        <div className="lookin-side">
          <p className="lookin-now" id="lookin-now" aria-live="polite" data-bad={refused}>
            <span key={phase + state.reason}>{sentence(state)}</span>
          </p>
          <p className="lookin-time" id="lookin-time">
            {phase === 'live' ? timeLeftText(state.left_s, state.max_s) : null}
          </p>
          <button
            type="button"
            id="lookin-button"
            className={button.tone}
            onClick={phase === 'idle' || phase === 'ended' ? start : stop}
          >
            <Icon name={button.icon} />
            {button.label}
          </button>
          <p className="lookin-rule" id="lookin-rule">
            {SIGN_RULE}
          </p>
          <p className="hint">{NOT_SAVED}</p>
        </div>
      </div>
    </ViewSection>
  );
}
