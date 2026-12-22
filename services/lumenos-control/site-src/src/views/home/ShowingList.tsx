// What agents are showing on the Mirror right now (titles only; message bodies never reach
// this page).
import type { ShowingMessage } from '../../api/types';

const PLACEMENTS: Readonly<Record<string, string>> = {
  toast: 'Notification',
  card: 'Card',
  stage: 'Full screen',
};

function remaining(seconds: number): string {
  return seconds >= 60 ? Math.round(seconds / 60) + ' min left' : seconds + ' s left';
}

export function ShowingList({ showing }: { showing: readonly ShowingMessage[] }) {
  return (
    <>
      <ul id="showing" className="showing">
        {/* Messages carry no id; rows are plain text redrawn from each read, so position is
            their identity. */}
        {showing.map((message, index) => (
          <li key={index}>
            <b>{message.title || 'Untitled ' + message.type}</b>
            <small>
              {(PLACEMENTS[message.placement] || message.placement) + ' from ' + message.publisher}
            </small>
            <time>{remaining(message.remaining_s)}</time>
          </li>
        ))}
      </ul>
      <p id="showing-empty" className="empty" hidden={showing.length > 0}>
        No active agent messages.
      </p>
    </>
  );
}
