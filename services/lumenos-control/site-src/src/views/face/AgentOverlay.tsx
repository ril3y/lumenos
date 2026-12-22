// What agents would draw over the face in the simulator: toasts, the main card or the Stage.
import type { CSSProperties } from 'react';
import { M } from './editor/model';
import { useLoadedEditor, useSimulator } from './editor/useFaceEditor';

const TOASTS: readonly [string, string][] = [
  ['Hermes', 'Package delivered to the porch'],
  ['Calendar', 'Dentist in 30 minutes'],
  ['Home', 'Garage door is open'],
];

export function AgentOverlay() {
  const { boxes, catalog } = useLoadedEditor();
  const { overlay, scenario } = useSimulator();
  const slot = (app: string) => boxes.find((box) => M.slotApp(box, catalog) === app);
  const sample = M.SAMPLES[scenario];
  const toasts = overlay === 'toasts' ? slot('toasts') : undefined;
  const main = overlay === 'main' ? slot('agent-main') : undefined;
  return (
    <div className="fe-agent" aria-hidden="true">
      {toasts ? (
        <div
          className="fe-toasts"
          style={
            { '--x': toasts.x, '--y': toasts.y, '--w': toasts.w, '--h': toasts.h } as CSSProperties
          }
        >
          {TOASTS.slice(0, Number(toasts.apps[0]?.opts.max)).map(([app, text]) => (
            <div key={app} className="fe-toast">
              <b>{app}</b>
              <span>{text}</span>
            </div>
          ))}
        </div>
      ) : null}
      {main ? (
        <div
          className="fe-card"
          style={{ '--x': main.x, '--y': main.y, '--w': main.w } as CSSProperties}
        >
          <small>Hermes</small>
          <b>Tonight</b>
          <p>Dinner at 7 with the Parkers. Leave by 6:35; traffic is light.</p>
        </div>
      ) : null}
      {overlay === 'stage' ? (
        <div className="fe-stagebar">
          <b>{sample.clock}</b>
          <span>{sample.weather ? sample.weather.temp : '—'}</span>
        </div>
      ) : null}
    </div>
  );
}
