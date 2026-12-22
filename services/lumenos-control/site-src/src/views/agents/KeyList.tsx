// The list of agent keys, or the empty-state hint.
import type { AgentKey } from '../../api/types';
import { KeyRow } from './KeyRow';

export function KeyList({ keys }: { keys: readonly AgentKey[] }) {
  return (
    <>
      <ul id="keys" className="keys">
        {keys.map((key) => (
          <KeyRow key={key.id} agentKey={key} />
        ))}
      </ul>
      <p id="keys-empty" className="empty" hidden={keys.length > 0}>
        No agent keys yet. Add one below for each agent you trust.
      </p>
    </>
  );
}
