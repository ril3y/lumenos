import { useRef, useState } from 'react';
import { api, errorCode, hasStatus } from '../../api/client';
import { Tile } from '../../components/Tile';
import { ViewIntro } from '../../components/ViewIntro';
import { useOnShow } from '../../hooks/useOnShow';
import { usePassword } from '../../hooks/usePassword';
import { useSession } from '../../hooks/useSession';
import { useStatus } from '../../hooks/useStatus';
import { ViewSection } from '../../shell/ViewSection';

const path = '/owner/networks';
const unavailable = 'The Mirror could not confirm the list. Refresh to check.';
const errors: Readonly<Record<string, string>> = {
  networks_invalid:
    'Enter a local IP address or a network starting at its first address, like 192.168.3.0/24.',
  networks_duplicate: 'That entry is already on the list.',
  networks_missing: 'That entry was already removed.',
  networks_home: 'The Mirror needs its own network to stay on the list.',
  networks_mode: 'The configuration file permissions need repair before you can save.',
  networks_current: 'You cannot remove a network you’re connected through.',
  networks_stale: 'The list changed elsewhere. Check the updated list before trying again.',
  networks_unavailable: 'The Mirror could not confirm the list. Refresh to check.',
  networks_limit: 'Remove an entry before adding another. The limit is 16.',
  networks_password_required: 'Enter your Mirror password to change the list.',
};

type List = {
  networks: string[];
  protected: string[];
  home: string[];
  peer: string;
  revision: string;
  audit_recorded?: boolean;
};

function confirmed(reply: unknown): List {
  const list = reply as Partial<List> | null;
  if (
    !list ||
    typeof list.peer !== 'string' ||
    typeof list.revision !== 'string' ||
    !/^[a-f0-9]{64}$/.test(list.revision) ||
    !Array.isArray(list.networks) ||
    !list.networks.length ||
    list.networks.length > 16 ||
    !list.networks.every((n) => typeof n === 'string') ||
    !Array.isArray(list.home) ||
    !list.home.every((n) => typeof n === 'string' && list.networks?.includes(n)) ||
    !Array.isArray(list.protected) ||
    !list.protected.length ||
    !list.protected.every((n) => list.networks?.includes(n))
  )
    throw new Error(unavailable);
  return list as List;
}

export function NetworksView() {
  const { signin } = useSession();
  const status = useStatus();
  const { withPassword } = usePassword();
  const [list, setList] = useState<List | null>(null);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const running = useRef(false);

  // Hold the lock through readback. A lost POST response may have followed a successful write.
  async function run(change?: { op: 'add' | 'remove'; network: string }) {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    try {
      if (!change || !list) {
        setList(confirmed(await api(path)));
        return;
      }
      const { op, network } = change;
      const add = op === 'add';
      const reply = await withPassword(
        {
          why: add
            ? `Devices in ${network} will be able to reach this site and the agent API. They still need to sign in or use an agent key.`
            : `Devices in ${network} will lose access immediately unless another entry covers them. This includes connected agents.`,
          verb: add ? 'Allow access' : 'Remove access',
          danger: !add,
        },
        (password) => api(path, 'POST', { op, network, password, revision: list.revision }),
      );
      if (!reply.ok) return;
      const next = confirmed(reply.value);
      setList(next);
      if (add) setInput('');
      if (next.audit_recorded === false)
        status('Access changed, but the Mirror could not write the audit log.', 'error');
      else status(add ? 'Access allowed.' : 'Entry removed.');
    } catch (error) {
      setList(null);
      if (hasStatus(error, 401)) {
        signin('Please sign in again.');
        return;
      }
      status(
        errors[errorCode(error) ?? ''] ?? (error instanceof Error ? error.message : unavailable),
        'error',
      );
      if (change) {
        try {
          setList(confirmed(await api(path)));
        } catch (readError) {
          if (hasStatus(readError, 401)) signin('Please sign in again.');
        }
      }
    } finally {
      running.current = false;
      setBusy(false);
    }
  }

  useOnShow(() => void run());
  const full = list?.networks.length === 16;
  return (
    <ViewSection aria-labelledby="h-networks" aria-busy={busy} className="fit">
      <h2 id="h-networks" className="view-name">
        Allowed networks
      </h2>
      <ViewIntro
        actions={
          <button type="button" className="secondary" disabled={busy} onClick={() => void run()}>
            Refresh
          </button>
        }
      >
        Choose which devices can reach this site and the agent API. Each still needs a password or
        agent key.
      </ViewIntro>
      {!list ? (
        <p className="view-result">
          {busy ? 'Loading…' : 'List unavailable. Select Refresh before changing access.'}
        </p>
      ) : (
        <div className="networks-grid">
          <Tile title="Allowed addresses" titleId="networks-list">
            <p className="hint">
              You’re connecting from <code>{list.peer}</code>. To remove a range covering your
              address, connect through a different network first.
            </p>
            <ul className="tile-scroll" aria-label="Allowed addresses">
              {list.networks.map((network, index) => (
                <li key={index + '-' + network}>
                  <code>{network}</code>
                  {list.home.includes(network) ? (
                    <span className="hint">Mirror’s own network</span>
                  ) : list.protected.includes(network) ? (
                    <span className="hint">In use</span>
                  ) : (
                    <button
                      type="button"
                      className="danger"
                      aria-label={'Remove ' + network}
                      disabled={busy}
                      onClick={() => void run({ op: 'remove', network })}
                    >
                      Remove
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </Tile>
          <Tile title="Allow access" titleId="networks-add">
            <form
              onSubmit={(event) => {
                event.preventDefault();
                if (input.trim() && !full) void run({ op: 'add', network: input.trim() });
              }}
            >
              <label>
                IP address or CIDR
                <input
                  type="text"
                  autoCapitalize="none"
                  autoComplete="off"
                  spellCheck={false}
                  maxLength={64}
                  value={input}
                  placeholder="192.168.3.2"
                  disabled={busy || full}
                  onChange={(e) => setInput(e.target.value)}
                />
              </label>
              <p className="hint">
                {full
                  ? errors.networks_limit
                  : 'Use one local IP for a single device or a range like 192.168.3.0/24 for an entire network. This does not set up a VPN.'}
              </p>
              <button type="submit" disabled={busy || full || !input.trim()}>
                Add address
              </button>
            </form>
          </Tile>
        </div>
      )}
    </ViewSection>
  );
}
