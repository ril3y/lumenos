// SSH access: which keys can log in as `mirror`, adding and removing them, and the Mirror's own
// host key fingerprints to check when ssh first connects. Three tiles: the keys (their list
// scrolls inside the tile), adding one, and the fingerprints.
import { Tile } from '../../components/Tile';
import { ViewIntro } from '../../components/ViewIntro';
import { ViewSection } from '../../shell/ViewSection';
import { AddKeyForm } from './AddKeyForm';
import { HostKeys } from './HostKeys';
import { SshKeyList } from './SshKeyList';
import { useSsh } from './useSsh';

export function SshView() {
  const { value, busy, stale, read, add, remove } = useSsh();
  // Changes need a list the Mirror has just confirmed; Refresh only needs nothing else running.
  const locked = busy || stale;
  return (
    <ViewSection aria-labelledby="h-ssh" aria-busy={busy} className="fit ssh-view">
      <h2 id="h-ssh" className="view-name">
        SSH access
      </h2>
      <ViewIntro
        actions={
          <button type="button" className="secondary" disabled={busy} onClick={() => void read()}>
            Refresh
          </button>
        }
      >
        Choose which computers can log in to this Mirror over SSH. Each one uses its own key;
        password login stays off.
      </ViewIntro>
      {value === null ? (
        <p className="view-result">Loading…</p>
      ) : (
        <div className="ssh-grid">
          <Tile title="Keys that can log in" titleId="ssh-keys-title" className="ssh-keys">
            <p className="hint">
              Log in with <code>ssh {value.account}@</code> and this Mirror’s address.
            </p>
            {stale && (
              <p className="hint ssh-stale" role="status">
                This list is not confirmed. Select Refresh before changing keys.
              </p>
            )}
            <div className="ssh-key-scroll tile-scroll">
              <SshKeyList
                keys={value.keys}
                otherLines={value.other_lines}
                busy={locked}
                onRemove={(key, last) => void remove(key, last, value.other_lines)}
              />
            </div>
          </Tile>
          <Tile title="Add a key" titleId="ssh-add-title" className="ssh-add">
            <AddKeyForm busy={locked} full={value.keys.length >= value.limit} onAdd={add} />
          </Tile>
          <Tile title="This Mirror’s fingerprint" titleId="ssh-host-title" className="ssh-host">
            <p className="hint">
              The first time you connect, ssh asks you to confirm the Mirror’s fingerprint. It
              should match one of these.
            </p>
            <HostKeys keys={value.host_keys} />
          </Tile>
        </div>
      )}
    </ViewSection>
  );
}
