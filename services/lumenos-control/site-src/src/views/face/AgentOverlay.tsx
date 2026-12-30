// What agents draw over the face: in the editor, sample toasts, the main card or the Stage; on the
// Mirror page's live view, the messages showing now (titles and publishers only; message bodies
// never reach the owner site).
import type { CSSProperties } from 'react';
import type { ShowingMessage } from '../../api/types';
import { M } from './editor/model';
import { useLoadedEditor, useSimulator } from './editor/useFaceEditor';

const TOASTS: readonly [string, string][] = [
  ['Hermes', 'Package delivered to the porch'],
  ['Calendar', 'Dentist in 30 minutes'],
  ['Home', 'Garage door is open'],
];
const CARD = {
  from: 'Hermes',
  title: 'Tonight',
  body: 'Dinner at 7 with the Parkers. Leave by 6:35; traffic is light.',
};

interface Props {
  /** The messages on the Mirror now; the samples are drawn when absent. */
  messages?: readonly ShowingMessage[] | undefined;
}

const titleOf = (message: ShowingMessage) => message.title || 'Untitled ' + message.type;

export function AgentOverlay({ messages }: Props) {
  const { boxes, catalog } = useLoadedEditor();
  const { overlay, scenario } = useSimulator();
  const slot = (app: string) => boxes.find((box) => M.slotApp(box, catalog) === app);
  const sample = M.SAMPLES[scenario];
  const toasts = overlay === 'toasts' ? slot('toasts') : undefined;
  const main = overlay === 'main' ? slot('agent-main') : undefined;
  const toastRows: readonly [string, string][] = messages
    ? messages.filter((m) => m.placement === 'toast').map((m) => [m.publisher, titleOf(m)])
    : TOASTS;
  const liveCard = messages?.find((m) => m.placement === 'card');
  const card = messages
    ? liveCard && { from: liveCard.publisher, title: titleOf(liveCard), body: '' }
    : CARD;
  return (
    <div className="fe-agent" aria-hidden="true">
      {toasts ? (
        <div
          className="fe-toasts"
          style={
            { '--x': toasts.x, '--y': toasts.y, '--w': toasts.w, '--h': toasts.h } as CSSProperties
          }
        >
          {toastRows.slice(0, Number(toasts.apps[0]?.opts.max)).map(([app, text], index) => (
            <div key={index} className="fe-toast">
              <b>{app}</b>
              <span>{text}</span>
            </div>
          ))}
        </div>
      ) : null}
      {main && card ? (
        <div
          className="fe-card"
          style={{ '--x': main.x, '--y': main.y, '--w': main.w } as CSSProperties}
        >
          <small>{card.from}</small>
          <b>{card.title}</b>
          {card.body ? <p>{card.body}</p> : null}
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
