// SSH access: which keys can log in as `mirror`, adding and removing them, and the Mirror's own
// host key fingerprints to check when ssh first connects.
import { ViewSection } from '../../shell/ViewSection';
import { AddKeyForm } from './AddKeyForm';
import { HostKeys } from './HostKeys';
import { SshKeyList } from './SshKeyList';
import { useSsh } from './useSsh';

export function SshView() {
  const { value, busy, read, add, remove } = useSsh();
  return (
    <ViewSection aria-labelledby="h-ssh" aria-busy={busy}>
      <header className="view-head">
        <h1 id="h-ssh">SSH access</h1>
        <p className="lede">
          Choose which computers can log in to this Mirror over SSH. Each one uses its own key;
          password login stays off.
        </p>
      </header>
      {value === null ? (
        <p className="empty">Loading…</p>
      ) : (
        <>
          <h2>Keys that can log in</h2>
          <p className="hint">
            Log in with <code>ssh {value.account}@</code> and this Mirror’s address.
          </p>
          <SshKeyList
            keys={value.keys}
            otherLines={value.other_lines}
            busy={busy}
            onRemove={(key, last) => void remove(key, last, value.other_lines)}
          />
          <h2>Add a key</h2>
          <AddKeyForm busy={busy} full={value.keys.length >= value.limit} onAdd={add} />
          <h2>This Mirror’s fingerprint</h2>
          <p className="hint">
            The first time you connect, ssh asks you to confirm the Mirror’s fingerprint. It should
            match one of these.
          </p>
          <HostKeys keys={value.host_keys} />
        </>
      )}
      <div className="actions">
        <button type="button" disabled={busy} onClick={() => void read()}>
          Refresh
        </button>
      </div>
    </ViewSection>
  );
}
