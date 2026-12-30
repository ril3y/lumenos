// The agent keys tile: the list (scrolling inside the tile on laptops) or the empty-state hint.
import type { AgentKey } from '../../api/types';
import { KeyRow } from './KeyRow';

export function KeyList({ keys }: { keys: readonly AgentKey[] }) {
  return (
    <section className="tile agents-keys" aria-labelledby="agents-keys-title">
      <div className="agents-keys-head">
        <h3 id="agents-keys-title" className="tile-title">
          keys
        </h3>
        <span className="agents-count">{keys.length}</span>
      </div>
      <ul id="keys" className="keys tile-scroll">
        {keys.map((key) => (
          <KeyRow key={key.id} agentKey={key} />
        ))}
      </ul>
      <p id="keys-empty" className="agents-empty" hidden={keys.length > 0}>
        No agent keys yet. Add one for each agent you trust.
      </p>
    </section>
  );
}
