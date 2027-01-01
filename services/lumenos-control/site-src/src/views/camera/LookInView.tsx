// Look in (#mirror/look): the Mirror's camera, live, for the signed-in owner. The Mirror shows
// its "Camera is being viewed" sign the whole time and stops sending pictures without it; nothing
// is saved. One button starts, stops and starts again, so keyboard focus stays where it is.
import { useEffect, useState } from 'react';
import { Icon } from '../../components/Icon';
import { useView } from '../../hooks/useView';
import { ViewSection } from '../../shell/ViewSection';
import { LookInPicture } from './LookInPicture';
import type { LookInState } from './lookIn';
import {
  ASLEEP_NOTICE,
  endedText,
  IDLE_TEXT,
  LIVE,
  NOT_SAVED,
  SIGN_RULE,
  startingText,
  timeLeftText,
  WAKING_AFTER_MS,
} from './messages';
import { useLookIn } from './useLookIn';

function sentence(state: LookInState, waited_ms: number, asleep: boolean): string {
  switch (state.phase) {
    case 'starting':
      return startingText(waited_ms, asleep);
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
  const { capable, state, asleep, start, stop, pictureFailed } = useLookIn();
  const { phase } = state;
  const button = BUTTON[phase];
  const waiting = phase === 'starting';
  const refused = phase === 'ended' && state.reason !== 'stopped';
  // The Mirror said its screen was asleep: the start says at once that it is being woken.
  // Otherwise a start still waiting after a moment is waiting for the screen to come on: say so.
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setTimeout(() => setSlow(true), WAKING_AFTER_MS);
    return () => {
      window.clearTimeout(timer);
      setSlow(false);
    };
  }, [waiting]);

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
            <span key={phase + state.reason + (waiting && slow ? 'slow' : '')}>
              {sentence(state, waiting && slow ? WAKING_AFTER_MS : 0, asleep)}
            </span>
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
          {asleep && (phase === 'idle' || phase === 'ended') ? (
            <p className="lookin-asleep" id="lookin-asleep" role="status">
              {ASLEEP_NOTICE}
            </p>
          ) : null}
          <p className="lookin-rule" id="lookin-rule">
            {SIGN_RULE}
          </p>
          <p className="hint">{NOT_SAVED}</p>
        </div>
      </div>
    </ViewSection>
  );
}
