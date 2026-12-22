// One agent key: name, permission chips, dates and a Revoke button (password confirmed).
import { api } from '../../api/client';
import type { AgentKey } from '../../api/types';
import { useAction } from '../../hooks/useAction';
import { usePassword } from '../../hooks/usePassword';
import { useSession } from '../../hooks/useSession';
import { formatWhen } from './formatTime';
import { revokeReason, scopeLabel } from './scopes';

function keyMeta(key: AgentKey): string {
  const lastUsed = key.last_used ? formatWhen(key.last_used) : 'never';
  const expiry = key.expires_at ? 'Expires ' + formatWhen(key.expires_at) : 'Never expires';
  return 'Created ' + formatWhen(key.created) + ' · Last used ' + lastUsed + ' · ' + expiry;
}

export function KeyRow({ agentKey }: { agentKey: AgentKey }) {
  const { busy, run } = useAction();
  const { withPassword } = usePassword();
  const { refresh } = useSession();

  const revoke = () =>
    run(async () => {
      const outcome = await withPassword(
        { why: revokeReason(agentKey.name), verb: 'Revoke key', danger: true },
        (password) => api('/owner/keys/' + agentKey.id, 'DELETE', { password }),
      );
      if (!outcome.ok) return false;
      await refresh();
    }, 'Key revoked.');

  return (
    <li>
      <div>
        <p className="key-name">{agentKey.name}</p>
        <div className="chips">
          {agentKey.scopes.map((scope, index) => (
            <span key={index} className="chip">
              {scopeLabel(scope)}
            </span>
          ))}
        </div>
        <p className="key-meta">{keyMeta(agentKey)}</p>
      </div>
      <div className="revoke">
        <button
          type="button"
          className="danger"
          aria-label={'Revoke ' + agentKey.name}
          disabled={busy}
          onClick={() => void revoke()}
        >
          Revoke
        </button>
      </div>
    </li>
  );
}
