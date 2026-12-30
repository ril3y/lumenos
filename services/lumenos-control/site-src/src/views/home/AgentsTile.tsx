// Home's agents tile: the agent messages on the Mirror now (titles only) and how many keys exist.
// Links to Agents.
import type { ShowingMessage } from '../../api/types';
import { HomeTile } from './HomeTile';
import { ShowingList } from './ShowingList';

/** At most this many titles; the rest are counted. */
const SHOWN = 3;

export function AgentsTile({
  showing,
  keyCount,
}: {
  showing: readonly ShowingMessage[];
  keyCount: number;
}) {
  const rest = showing.length - SHOWN;
  return (
    <HomeTile href="#agents" title="agents">
      <ShowingList showing={showing.slice(0, SHOWN)} />
      {rest > 0 ? <span className="home-meta">{'and ' + rest + ' more'}</span> : null}
      <span className="home-meta">{keyCount === 1 ? '1 agent key' : keyCount + ' agent keys'}</span>
    </HomeTile>
  );
}
